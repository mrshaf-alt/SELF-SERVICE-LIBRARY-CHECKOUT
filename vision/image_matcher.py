"""Image matcher: names a cropped book photo by comparing it with reference photos of every copy.

How it works
    1. build:  every reference photo (front cover and spine of each copy) is turned into an
               embedding (a list of numbers describing the picture) with CLIP, and saved.
    2. match:  each new crop is embedded the same way (also turned 90 degrees both ways, for
               sideways spines) and compared with every reference by cosine similarity. The
               best score per copy is kept and turned into a confidence for the top 3 copies.

Reference photos: one folder, files named by copy code, e.g.
    BK001-A_front.jpg   BK001-A_spine.jpg   BK001-A_front2.jpg   (any text after the underscore)

Run from the repo root:
    pip install -r vision/requirements-vision.txt
    python vision/image_matcher.py build C:/path/to/reference-photos
    python vision/image_matcher.py match C:/path/to/book-crops-folder
    python vision/image_matcher.py match C:/path/to/book-crops-folder --json matches.json

The JSON file is in the agreed format and goes straight to the checkout bridge:
    python vision/checkout_bridge.py --user LIB1A2B3C --matches matches.json
or let the bridge call the matcher itself:
    python vision/checkout_bridge.py --user LIB1A2B3C --matcher image C:/path/to/book-crops-folder
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

VISION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VISION_DIR.parent
DEFAULT_INDEX = VISION_DIR / "matcher_index.npz"         # in .gitignore: rebuild it from the photos
CATALOGUE_CSV = REPO_ROOT / "data" / "catalogue.csv"
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
COPY_CODE = re.compile(r"^(BK\d+-[A-Z]+)(?:[_\s-].*)?$", re.IGNORECASE)

# CLIP's own scale for turning similarities into probabilities. Higher = more decisive.
TEMPERATURE = 100.0
# Best cosine similarity below this means "probably not a catalogue book": never confident.
# A starting value for CLIP ViT-B-32; tune it with the evaluation results.
MIN_SIMILARITY = 0.75


# ---------- embedders ----------
class ClipEmbedder:
    """CLIP image embeddings via open_clip (downloads the model weights on first use)."""
    name = "clip-vit-b-32"

    def __init__(self, device=None):
        import open_clip
        import torch
        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.model, _, self.preprocess = open_clip.create_model_and_transforms(
            "ViT-B-32", pretrained="laion2b_s34b_b79k", device=self.device)
        self.model.eval()

    def __call__(self, images):
        """images: list of PIL images. Returns an (n, d) array of unit-length vectors."""
        with self.torch.no_grad():
            batch = self.torch.stack([self.preprocess(image) for image in images]).to(self.device)
            features = self.model.encode_image(batch).float()
            features /= features.norm(dim=-1, keepdim=True)
        return features.cpu().numpy()


class TinyEmbedder:
    """A crude stand-in (shrunken colour picture). Only for tests: it needs no download."""
    name = "tiny-test"

    def __call__(self, images):
        vectors = np.stack([np.asarray(image.convert("RGB").resize((16, 16)), dtype=np.float32).ravel()
                            for image in images])
        vectors -= vectors.mean(axis=1, keepdims=True)
        return vectors / (np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9)


def open_image(path):
    return ImageOps.exif_transpose(Image.open(path)).convert("RGB")


# ---------- reference photos ----------
def catalogue_codes(path=CATALOGUE_CSV):
    if not Path(path).is_file():
        return set()
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return {row["copy_code"].strip().upper() for row in csv.DictReader(handle) if row.get("copy_code")}


def scan_reference_photos(folder, known_codes=None):
    """Returns (photos, problems): photos = [(copy_code, path)], problems = list of messages."""
    photos, problems = [], []
    for path in sorted(Path(folder).rglob("*")):
        if not path.is_file() or path.suffix.lower() not in IMAGE_TYPES:
            continue
        found = COPY_CODE.match(path.stem)
        if not found:
            problems.append(f"{path.name}: name does not start with a copy code like BK001-A")
            continue
        code = found.group(1).upper()
        if known_codes and code not in known_codes:
            problems.append(f"{path.name}: {code} is not in the catalogue")
            continue
        photos.append((code, path))
    return photos, problems


def build_index(folder, embedder, out=DEFAULT_INDEX, known_codes=None, batch_size=16):
    """Embed every reference photo and save the index. Returns a summary dictionary."""
    photos, problems = scan_reference_photos(folder, known_codes)
    if not photos:
        raise SystemExit("No usable reference photos found. Name them like BK001-A_front.jpg.")
    vectors = []
    for start in range(0, len(photos), batch_size):
        chunk = photos[start:start + batch_size]
        vectors.append(embedder([open_image(path) for _, path in chunk]))
    codes = np.array([code for code, _ in photos])
    np.savez_compressed(out, codes=codes, vectors=np.vstack(vectors).astype(np.float32),
                        files=np.array([path.name for _, path in photos]), model=np.array(embedder.name))
    covered = set(codes.tolist())
    missing = sorted((known_codes or set()) - covered)
    return {"photos": len(photos), "copies": len(covered), "missing": missing, "problems": problems, "out": out}


# ---------- matching ----------
class ImageMatcher:
    def __init__(self, embedder, index=DEFAULT_INDEX, available=None,
                 temperature=TEMPERATURE, min_similarity=MIN_SIMILARITY):
        data = np.load(index, allow_pickle=False)
        if str(data["model"]) != embedder.name:
            raise SystemExit(f"The index was built with {data['model']}, not {embedder.name}. Rebuild it.")
        self.codes, self.vectors = data["codes"], data["vectors"]
        self.embedder = embedder
        self.available = available            # optional set of copy codes that can be borrowed now
        self.temperature, self.min_similarity = temperature, min_similarity

    def scores(self, image):
        """Best similarity per copy code, trying the crop upright and turned both ways."""
        views = [image, image.rotate(90, expand=True), image.rotate(270, expand=True)]
        similarity = (self.embedder(views) @ self.vectors.T).max(axis=0)
        best = {}
        for code, value in zip(self.codes.tolist(), similarity.tolist()):
            if self.available is None or code in self.available:
                best[code] = max(best.get(code, -1.0), value)
        return best

    def match(self, image):
        """Returns {"copy_code", "confidence", "top3", "similarity"} or None if nothing to compare with."""
        best = self.scores(image)
        if not best:
            return None
        codes = list(best)
        sims = np.array([best[c] for c in codes])
        probs = np.exp(self.temperature * (sims - sims.max()))
        probs /= probs.sum()
        order = np.argsort(-probs)[:3]
        top3 = [[codes[i], round(float(probs[i]), 3)] for i in order]
        confidence = top3[0][1]
        if sims[order[0]] < self.min_similarity:            # looks like nothing in the catalogue
            confidence = min(confidence, 0.5)
        return {"copy_code": top3[0][0], "confidence": round(confidence, 3), "top3": top3,
                "similarity": round(float(sims[order[0]]), 3)}

    def __call__(self, image_path):
        return self.match(open_image(image_path))


def collect_images(paths):
    images = []
    for path in map(Path, paths):
        if path.is_dir():
            images += sorted(p for p in path.iterdir() if p.suffix.lower() in IMAGE_TYPES)
        elif path.suffix.lower() in IMAGE_TYPES:
            images.append(path)
    return images


def main(argv=None, embedder=None):
    parser = argparse.ArgumentParser(description="Build the reference index, or match book crops.")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="Embed the reference photos")
    build.add_argument("folder", type=Path)
    build.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    match = sub.add_parser("match", help="Name book crops")
    match.add_argument("images", nargs="+")
    match.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    match.add_argument("--json", type=Path, help="Save the matches here for the checkout bridge")
    args = parser.parse_args(argv)

    embedder = embedder or ClipEmbedder()
    if args.command == "build":
        if not args.folder.is_dir():
            parser.error(f"Folder not found: {args.folder}")
        s = build_index(args.folder, embedder, args.index, catalogue_codes())
        print(f"Indexed {s['photos']} photos of {s['copies']} copies -> {s['out']}")
        for problem in s["problems"]:
            print(f"  Skipped {problem}")
        if s["missing"]:
            print(f"  No photos yet for {len(s['missing'])} catalogue copies: {', '.join(s['missing'])}")
        return 0

    if not args.index.is_file():
        parser.error(f"No index at {args.index}. Run the build command first.")
    matcher = ImageMatcher(embedder, args.index)
    results = []
    for path in collect_images(args.images):
        result = matcher(path)
        result["image"] = str(path)
        results.append(result)
        guesses = ", ".join(f"{code} {conf:.0%}" for code, conf in result["top3"])
        print(f"{path.name}: {result['copy_code']} ({result['confidence']:.0%}) | top 3: {guesses}")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"Saved {len(results)} matches to {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
