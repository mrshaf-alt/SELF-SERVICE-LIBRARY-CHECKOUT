"""Unified book matcher: Barcode/ISBN -> CLIP visual embeddings -> rotated OCR tie-breaker.

Produces the agreed Group 5 backend contract for every cropped book photo:
    {
        "copy_code": "BK001-A",
        "confidence": 0.93,
        "top3": [["BK001-A", 0.93], ["BK014-A", 0.04], ["BK022-A", 0.02]],
        "method": "barcode" | "clip" | "clip+ocr_tiebreak" | "ocr_isbn" | "ocr",
        ...
    }

Reference photo layouts supported by `build`:
    1. Copy-code filenames:  BK001-A_front.jpg, BK001-A_spine.jpg
    2. Book-ID filenames:    BK001_front_01.jpg  (mapped via catalogue.csv when unique)
    3. Subfolders per book:  BK001/IMG_9464.jpg  or  BK001-A/front.jpg

Run from the repo root:
    python vision/matcher.py build /path/to/reference-photos
    python vision/matcher.py match /path/to/book-crops --json matches.json
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
from PIL import Image, ImageOps

VISION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VISION_DIR.parent
if str(VISION_DIR) not in sys.path:
    sys.path.insert(0, str(VISION_DIR))       # so fast_ocr is found however this file is imported
DEFAULT_INDEX = VISION_DIR / "matcher_index.npz"
CATALOGUE_CSV = REPO_ROOT / "data" / "catalogue.csv"

IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
COPY_CODE_RE = re.compile(r"^(BK\d+-[A-Z]+)(?:[_\s-].*)?$", re.IGNORECASE)
BOOK_ID_RE = re.compile(r"^(BK\d+)(?:[_\s-].*)?$", re.IGNORECASE)
ISBN_RE = re.compile(r"(?:97[89][\s-]?(?:\d[\s-]?){9}\d|\b\d{9}[\dXx]\b)")

try:
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
except ImportError:
    pass


# ---------- configuration ----------
@dataclass
class FusionConfig:
    temperature: float = 100.0
    min_similarity: float = 0.75
    min_margin: float = 0.04
    auto_accept_threshold: float = 0.80
    ocr_tiebreak_min: float = 0.55
    ocr_tiebreak_gap: float = 0.15
    ocr_conflict_min: float = 0.65
    ocr_only_gap: float = 0.15


# ---------- catalogue helpers ----------
def normalize_isbn(value: str | None) -> str:
    """Keep only digits (and trailing X for ISBN-10)."""
    if not value:
        return ""
    cleaned = re.sub(r"[^0-9Xx]", "", str(value)).upper()
    return cleaned if len(cleaned) in (10, 13) else ""


def load_catalogue_entries(
    catalogue_csv: Path | str = CATALOGUE_CSV,
) -> list[dict[str, str]]:
    """Load book entries from data/catalogue.csv."""
    path = Path(catalogue_csv)
    if not path.is_file():
        return []
    entries: list[dict[str, str]] = []
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code = (row.get("copy_code") or "").strip().upper()
            if not code:
                continue
            book_id = (row.get("book_id") or "").strip().upper()
            if not book_id and "-" in code:
                book_id = code.split("-", 1)[0]
            title = (row.get("title") or "").strip()
            author = (row.get("author") or "").strip()
            isbn = normalize_isbn(row.get("isbn"))
            text = " ".join(p for p in (title, author, isbn) if p).strip()
            entries.append(
                {
                    "copy_code": code,
                    "book_id": book_id,
                    "title": title,
                    "author": author,
                    "isbn": isbn,
                    "text": text,
                }
            )
    return entries


class CatalogueLookup:
    """Fast lookup tables for copy codes, book IDs, ISBNs, and searchable text."""

    def __init__(self, entries: Iterable[dict[str, Any]]):
        self.by_copy: dict[str, dict[str, str]] = {}
        self.by_book_id: dict[str, list[str]] = {}
        self.by_isbn: dict[str, list[str]] = {}
        for raw in entries:
            code = str(raw.get("copy_code") or "").strip().upper()
            if not code:
                continue
            book_id = str(raw.get("book_id") or "").strip().upper()
            if not book_id and "-" in code:
                book_id = code.split("-", 1)[0]
            title = str(raw.get("title") or "").strip()
            author = str(raw.get("author") or "").strip()
            isbn = normalize_isbn(raw.get("isbn"))
            text = str(raw.get("text") or " ".join(p for p in (title, author, isbn) if p)).strip()
            entry = {
                "copy_code": code,
                "book_id": book_id,
                "title": title,
                "author": author,
                "isbn": isbn,
                "text": text,
            }
            self.by_copy[code] = entry
            if book_id:
                self.by_book_id.setdefault(book_id, []).append(code)
            if isbn:
                self.by_isbn.setdefault(isbn, []).append(code)

    @property
    def copy_codes(self) -> set[str]:
        return set(self.by_copy)

    def resolve_book_id(self, book_id: str, available: set[str] | None = None) -> str | None:
        """Map BK001 -> BK001-A only when unambiguous among available copies."""
        codes = self.by_book_id.get(book_id.upper(), [])
        if available is not None:
            codes = [c for c in codes if c in available]
        return codes[0] if len(codes) == 1 else None

    def resolve_isbn(self, raw_isbn: str, available: set[str] | None = None) -> str | None:
        isbn = normalize_isbn(raw_isbn)
        if not isbn:
            return None
        codes = self.by_isbn.get(isbn, [])
        if available is not None:
            codes = [c for c in codes if c in available]
        return codes[0] if len(codes) == 1 else None

    def resolve_barcode(self, token: str, available: set[str] | None = None) -> str | None:
        """Match a scanned barcode/QR string against copy_code, unique book_id, or unique ISBN."""
        clean = (token or "").strip()
        if not clean:
            return None
        upper = clean.upper()
        if upper in self.by_copy:
            if available is None or upper in available:
                return upper
            return None
        if BOOK_ID_RE.fullmatch(upper):
            return self.resolve_book_id(upper, available)
        return self.resolve_isbn(clean, available)


# ---------- image I/O & embedders ----------
def open_image(path: Path | str) -> Image.Image:
    return ImageOps.exif_transpose(Image.open(path)).convert("RGB")


class ClipEmbedder:
    """CLIP ViT-B-32 image embeddings via open_clip."""

    name = "clip-vit-b-32"

    def __init__(self, device: str | None = None):
        import open_clip
        import torch

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.model, _, self.preprocess = open_clip.create_model_and_transforms(
            "ViT-B-32", pretrained="laion2b_s34b_b79k", device=self.device
        )
        self.model.eval()

    def __call__(self, images: list[Image.Image]) -> np.ndarray:
        with self.torch.no_grad():
            batch = self.torch.stack([self.preprocess(img) for img in images]).to(self.device)
            features = self.model.encode_image(batch).float()
            features /= features.norm(dim=-1, keepdim=True)
        return features.cpu().numpy()


class TinyEmbedder:
    """Lightweight deterministic embedder for unit tests (no model download)."""

    name = "tiny-test"

    def __call__(self, images: list[Image.Image]) -> np.ndarray:
        vectors = np.stack(
            [
                np.asarray(img.convert("RGB").resize((16, 16)), dtype=np.float32).ravel()
                for img in images
            ]
        )
        vectors -= vectors.mean(axis=1, keepdims=True)
        return vectors / (np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9)


# ---------- reference photo scanning & index building ----------
def _infer_copy_code(
    path: Path,
    root: Path,
    lookup: CatalogueLookup | None,
    known_codes: set[str] | None,
) -> tuple[str | None, str | None]:
    """Infer copy_code from filename or parent folder name (supports BK001-A_front.jpg,
    BK001_front_01.jpg, and BK001/IMG_9464.jpg)."""
    candidates: list[str] = [path.stem]
    try:
        rel_parents = path.relative_to(root).parts[:-1]
    except ValueError:
        rel_parents = ()
    candidates.extend(reversed(rel_parents))

    for label in candidates:
        m_copy = COPY_CODE_RE.match(label)
        if m_copy:
            code = m_copy.group(1).upper()
            if known_codes and code not in known_codes:
                return None, f"{path.name}: {code} is not in the catalogue"
            return code, None

        m_book = BOOK_ID_RE.match(label)
        if m_book:
            book_id = m_book.group(1).upper()
            if lookup is not None:
                resolved = lookup.resolve_book_id(book_id)
                if resolved:
                    return resolved, None
                if book_id in lookup.by_book_id:
                    return None, f"{path.name}: {book_id} has multiple copies; use copy_code (e.g. {book_id}-A)"
                return None, f"{path.name}: {book_id} is not in the catalogue"
            if known_codes:
                matches = [c for c in known_codes if c.startswith(f"{book_id}-")]
                if len(matches) == 1:
                    return matches[0], None
                return None, f"{path.name}: {book_id} could not be mapped uniquely to a copy code"

    return None, f"{path.name}: name/folder does not start with a copy code (BK001-A) or book ID (BK001)"


def scan_reference_photos(
    folder: Path | str,
    known_codes: set[str] | None = None,
    lookup: CatalogueLookup | None = None,
) -> tuple[list[tuple[str, Path]], list[str]]:
    """Scan a reference folder (flat or BK001/ subfolders). Returns (photos, problems)."""
    root = Path(folder)
    codes = known_codes if known_codes is not None else (lookup.copy_codes if lookup else None)
    photos: list[tuple[str, Path]] = []
    problems: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in IMAGE_TYPES:
            continue
        code, problem = _infer_copy_code(path, root, lookup, codes)
        if problem:
            problems.append(problem)
        elif code:
            photos.append((code, path))
    return photos, problems


def build_index(
    folder: Path | str,
    embedder: Any,
    out: Path | str = DEFAULT_INDEX,
    known_codes: set[str] | None = None,
    lookup: CatalogueLookup | None = None,
    batch_size: int = 16,
) -> dict[str, Any]:
    """Embed every reference photo and save the compressed .npz index."""
    photos, problems = scan_reference_photos(folder, known_codes=known_codes, lookup=lookup)
    if not photos:
        raise SystemExit(
            "No usable reference photos found. Name files BK001-A_front.jpg or place them in BK001/ folders."
        )
    vectors = []
    for start in range(0, len(photos), batch_size):
        chunk = photos[start : start + batch_size]
        vectors.append(embedder([open_image(path) for _, path in chunk]))
    codes = np.array([code for code, _ in photos])
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_path,
        codes=codes,
        vectors=np.vstack(vectors).astype(np.float32),
        files=np.array([path.name for _, path in photos]),
        model=np.array(embedder.name),
    )
    covered = set(codes.tolist())
    expected = known_codes if known_codes is not None else (lookup.copy_codes if lookup else set())
    missing = sorted(expected - covered)
    return {
        "photos": len(photos),
        "copies": len(covered),
        "missing": missing,
        "problems": problems,
        "out": out_path,
    }


# ---------- Stage 1: Barcode / QR reader ----------
def default_barcode_reader(image: Image.Image) -> list[str]:
    """Read any barcodes/QR codes in a PIL image using pyzbar (if installed) or OpenCV QR."""
    tokens: list[str] = []
    try:
        from pyzbar.pyzbar import decode as zbar_decode  # type: ignore

        for obj in zbar_decode(image):
            data = obj.data.decode("utf-8", errors="ignore").strip()
            if data and data not in tokens:
                tokens.append(data)
    except ImportError:
        pass

    if not tokens:
        try:
            import cv2

            arr = np.asarray(image.convert("RGB"))[:, :, ::-1]
            detector = cv2.QRCodeDetector()
            data, _, _ = detector.detectAndDecode(arr)
            if data and data.strip():
                tokens.append(data.strip())
        except ImportError:
            pass
    return tokens


# ---------- Stage 3: Rotated OCR & fuzzy scoring ----------
def _text_score(ocr_text: str, catalogue_text: str) -> float:
    """0..1 fuzzy score balancing token_set (extra cover words) and token_sort (coverage)."""
    try:
        from rapidfuzz import fuzz

        return (
            fuzz.token_set_ratio(ocr_text, catalogue_text)
            + fuzz.token_sort_ratio(ocr_text, catalogue_text)
        ) / 200.0
    except ImportError:
        from difflib import SequenceMatcher

        ocr_tokens = sorted(set(re.findall(r"[a-z0-9]+", ocr_text.lower())))
        cat_tokens = sorted(set(re.findall(r"[a-z0-9]+", catalogue_text.lower())))
        if not ocr_tokens or not cat_tokens:
            return 0.0
        overlap = len(set(ocr_tokens) & set(cat_tokens)) / max(len(set(ocr_tokens)), len(set(cat_tokens)))
        seq = SequenceMatcher(None, " ".join(ocr_tokens), " ".join(cat_tokens)).ratio()
        return 0.5 * (overlap + seq)


def extract_isbns(text: str) -> list[str]:
    """Find candidate ISBN-13 / ISBN-10 tokens inside OCR text."""
    found: list[str] = []
    for match in ISBN_RE.findall(text or ""):
        norm = normalize_isbn(match)
        if norm and norm not in found:
            found.append(norm)
    return found


class EasyOcrReader:
    """EasyOCR reader returning the texts found in a crop, best reading first. Uses fast_ocr: the most
    likely direction first (sideways for spines, upright for covers), stopping once a reading is clear,
    instead of four full passes per book."""

    def __init__(self, gpu: bool = False, reader: Any = None):
        if reader is None:
            import easyocr

            reader = easyocr.Reader(["en"], gpu=gpu)
        self.reader = reader

    def __call__(self, image: Image.Image) -> list[str]:
        import fast_ocr

        return fast_ocr.read_book(self.reader, image)


# ---------- Unified Fusion Matcher ----------
class FusionMatcher:
    """3-stage closed-set book matcher: Barcode/ISBN -> CLIP (4-way) -> rotated OCR tie-breaker."""

    def __init__(
        self,
        catalogue: CatalogueLookup | Iterable[dict[str, Any]],
        embedder: Any | None = None,
        index: Path | str | None = DEFAULT_INDEX,
        available: set[str] | None = None,
        barcode_fn: Callable[[Image.Image], list[str]] | None = default_barcode_reader,
        ocr_fn: Callable[[Image.Image], list[str] | str] | None = None,
        config: FusionConfig | None = None,
    ):
        self.lookup = catalogue if isinstance(catalogue, CatalogueLookup) else CatalogueLookup(catalogue)
        self.available = set(available) if available is not None else None
        self.barcode_fn = barcode_fn
        self.ocr_fn = ocr_fn
        self.config = config or FusionConfig()

        self.embedder = embedder
        self.codes: np.ndarray | None = None
        self.vectors: np.ndarray | None = None
        if embedder is not None and index is not None and Path(index).is_file():
            data = np.load(index, allow_pickle=False)
            if str(data["model"]) != embedder.name:
                raise SystemExit(
                    f"The index was built with {data['model']}, not {embedder.name}. Rebuild it."
                )
            self.codes = data["codes"]
            self.vectors = data["vectors"]

    def _effective_available(self, available: set[str] | None) -> set[str] | None:
        if available is not None:
            return {c.upper() for c in available}
        return self.available

    def _clip_scores(
        self, image: Image.Image, available: set[str] | None
    ) -> dict[str, float]:
        """Max cosine similarity per distinct copy_code across 0/90/180/270 rotations."""
        if self.embedder is None or self.codes is None or self.vectors is None:
            return {}
        views = [
            image,
            image.rotate(90, expand=True),
            image.rotate(180, expand=True),
            image.rotate(270, expand=True),
        ]
        similarity = (self.embedder(views) @ self.vectors.T).max(axis=0)
        best: dict[str, float] = {}
        for code, value in zip(self.codes.tolist(), similarity.tolist()):
            code_u = str(code).upper()
            if available is None or code_u in available:
                best[code_u] = max(best.get(code_u, -1.0), float(value))
        return best

    def _run_ocr(self, image: Image.Image) -> list[str]:
        if self.ocr_fn is None:
            return []
        raw = self.ocr_fn(image)
        if isinstance(raw, str):
            return [raw] if raw.strip() else []
        return [t.strip() for t in (raw or []) if t and t.strip()]

    def _rank_ocr(
        self, texts: list[str], candidate_codes: Iterable[str]
    ) -> tuple[list[tuple[str, float]], str]:
        """Score candidate copies across all OCR orientation readings; keep best reading per copy."""
        codes = [c for c in candidate_codes if c in self.lookup.by_copy]
        if not texts or not codes:
            return [], ""
        best_per_code: dict[str, float] = {}
        best_text = ""
        best_overall = -1.0
        for text in texts:
            lower = text.lower()
            for code in codes:
                entry_text = self.lookup.by_copy[code]["text"].lower()
                if not entry_text:
                    continue
                score = _text_score(lower, entry_text)
                if score > best_per_code.get(code, -1.0):
                    best_per_code[code] = score
                if score > best_overall:
                    best_overall = score
                    best_text = text
        ranked = sorted(best_per_code.items(), key=lambda kv: kv[1], reverse=True)
        return ranked, best_text

    def match(
        self, image: Image.Image, available: set[str] | None = None
    ) -> dict[str, Any] | None:
        """Match one PIL book crop. Pass `available` for live DB availability without reloading."""
        avail = self._effective_available(available)

        # ---- Stage 1: Barcode / QR / Copy-Code Sticker ----
        if self.barcode_fn is not None:
            for token in self.barcode_fn(image) or []:
                code = self.lookup.resolve_barcode(token, avail)
                if code:
                    return {
                        "copy_code": code,
                        "confidence": 1.0,
                        "top3": [[code, 1.0]],
                        "method": "barcode",
                        "barcode": token,
                    }

        # ---- Stage 2: CLIP Visual Embeddings (4-way rotation, grouped per copy) ----
        clip_best = self._clip_scores(image, avail)
        if clip_best:
            codes = list(clip_best)
            sims = np.array([clip_best[c] for c in codes], dtype=np.float64)
            probs = np.exp(self.config.temperature * (sims - sims.max()))
            probs /= probs.sum()
            order = np.argsort(-probs)[:3]

            top3 = [[codes[i], round(float(probs[i]), 3)] for i in order]
            top1_code = top3[0][0]
            top1_prob = top3[0][1]
            top1_sim = float(sims[order[0]])
            margin = float(sims[order[0]] - sims[order[1]]) if len(order) > 1 else top1_sim

            confidence = top1_prob
            flag_reason = ""
            if top1_sim < self.config.min_similarity:
                confidence = min(confidence, 0.5)
                flag_reason = "low_similarity"
            elif margin < self.config.min_margin:
                confidence = min(confidence, 0.75)
                flag_reason = "close_top2_margin"

            needs_ocr = (
                self.ocr_fn is not None
                and (confidence < self.config.auto_accept_threshold or bool(flag_reason))
            )
            if not needs_ocr:
                return {
                    "copy_code": top1_code,
                    "confidence": round(confidence, 3),
                    "top3": top3,
                    "similarity": round(top1_sim, 3),
                    "margin": round(margin, 4),
                    "method": "clip",
                    "flag_reason": flag_reason,
                }

            # ---- Stage 3: Rotated OCR Tie-Breaker / Safety Check ----
            ocr_texts = self._run_ocr(image)
            for text in ocr_texts:
                for isbn in extract_isbns(text):
                    isbn_code = self.lookup.resolve_isbn(isbn, avail)
                    if isbn_code:
                        return {
                            "copy_code": isbn_code,
                            "confidence": 0.95,
                            "top3": [[isbn_code, 0.95]]
                            + [[c, s] for c, s in top3 if c != isbn_code][:2],
                            "similarity": round(top1_sim, 3),
                            "method": "ocr_isbn",
                            "ocr_text": text,
                        }

            all_codes = list(avail) if avail is not None else list(self.lookup.by_copy)
            ocr_all, best_text = self._rank_ocr(ocr_texts, all_codes)
            top3_codes = [c for c, _ in top3]
            ocr_top3 = [(c, s) for c, s in ocr_all if c in top3_codes]

            if ocr_top3:
                o1_code, o1_score = ocr_top3[0]
                o2_score = ocr_top3[1][1] if len(ocr_top3) > 1 else 0.0
                # Look-alike tie-break: CLIP already narrowed it to top-3 and OCR cleanly separates them
                if (
                    top1_sim >= self.config.min_similarity
                    and o1_score >= self.config.ocr_tiebreak_min
                    and (o1_score - o2_score) >= self.config.ocr_tiebreak_gap
                ):
                    reordered = [[o1_code, 0.85]] + [
                        [c, round(s * 0.15, 3)] for c, s in top3 if c != o1_code
                    ]
                    return {
                        "copy_code": o1_code,
                        "confidence": 0.85,
                        "top3": reordered[:3],
                        "similarity": round(top1_sim, 3),
                        "ocr_score": round(o1_score, 3),
                        "method": "clip+ocr_tiebreak",
                        "ocr_text": best_text,
                    }

            # Conflict safety: OCR strongly favours a book outside CLIP's top-1 -> flag for staff
            if ocr_all and ocr_all[0][0] != top1_code and ocr_all[0][1] >= self.config.ocr_conflict_min:
                confidence = min(confidence, 0.55)
                flag_reason = "ocr_conflict"

            return {
                "copy_code": top1_code,
                "confidence": round(confidence, 3),
                "top3": top3,
                "similarity": round(top1_sim, 3),
                "margin": round(margin, 4),
                "method": "clip",
                "flag_reason": flag_reason,
                "ocr_text": best_text,
            }

        # ---- Fallback: OCR-only mode (when no CLIP index is built yet) ----
        ocr_texts = self._run_ocr(image)
        if not ocr_texts:
            return None
        for text in ocr_texts:
            for isbn in extract_isbns(text):
                isbn_code = self.lookup.resolve_isbn(isbn, avail)
                if isbn_code:
                    return {
                        "copy_code": isbn_code,
                        "confidence": 0.95,
                        "top3": [[isbn_code, 0.95]],
                        "method": "ocr_isbn",
                        "ocr_text": text,
                    }
        all_codes = list(avail) if avail is not None else list(self.lookup.by_copy)
        ocr_ranked, best_text = self._rank_ocr(ocr_texts, all_codes)
        if not ocr_ranked:
            return None
        top3 = [[c, round(s, 3)] for c, s in ocr_ranked[:3]]
        conf = top3[0][1]
        flag_reason = ""
        if len(top3) > 1 and (conf - top3[1][1]) < self.config.ocr_only_gap:
            conf = min(conf, 0.5)
            flag_reason = "ocr_ambiguous"
        return {
            "copy_code": top3[0][0],
            "confidence": round(conf, 3),
            "top3": top3,
            "method": "ocr",
            "flag_reason": flag_reason,
            "ocr_text": best_text,
        }

    def __call__(
        self, image_path: Path | str, available: set[str] | None = None
    ) -> dict[str, Any] | None:
        return self.match(open_image(image_path), available=available)


# ---------- CLI ----------
def collect_images(paths: Iterable[Path | str]) -> list[Path]:
    images: list[Path] = []
    for path in map(Path, paths):
        if path.is_dir():
            images.extend(sorted(p for p in path.iterdir() if p.suffix.lower() in IMAGE_TYPES))
        elif path.suffix.lower() in IMAGE_TYPES:
            images.append(path)
    return images


def main(argv: list[str] | None = None, embedder: Any = None, ocr_fn: Any = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the reference index or match book crops with Barcode + CLIP + OCR fusion."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="Embed reference photos (flat or BK001/ folders)")
    b.add_argument("folder", type=Path)
    b.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    b.add_argument("--catalogue", type=Path, default=CATALOGUE_CSV)

    m = sub.add_parser("match", help="Match cropped book photos")
    m.add_argument("images", nargs="+")
    m.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    m.add_argument("--catalogue", type=Path, default=CATALOGUE_CSV)
    m.add_argument("--no-ocr", action="store_true", help="Disable OCR tie-breaker")
    m.add_argument("--gpu", action="store_true", help="Use GPU for EasyOCR")
    m.add_argument("--json", type=Path, help="Save matches in backend JSON format")

    args = parser.parse_args(argv)
    lookup = CatalogueLookup(load_catalogue_entries(args.catalogue))
    embedder = embedder or ClipEmbedder()

    if args.command == "build":
        if not args.folder.is_dir():
            parser.error(f"Folder not found: {args.folder}")
        s = build_index(args.folder, embedder, out=args.index, lookup=lookup)
        print(f"Indexed {s['photos']} photos of {s['copies']} copies -> {s['out']}")
        for problem in s["problems"]:
            print(f"  Skipped {problem}")
        if s["missing"]:
            print(f"  Missing reference photos for {len(s['missing'])} copies: {', '.join(s['missing'])}")
        return 0

    if not args.index.is_file():
        parser.error(f"No index at {args.index}. Run `build` first.")
    if ocr_fn is None and not args.no_ocr:
        try:
            ocr_fn = EasyOcrReader(gpu=args.gpu)
        except ImportError:
            ocr_fn = None

    matcher = FusionMatcher(lookup, embedder=embedder, index=args.index, ocr_fn=ocr_fn)
    results = []
    for path in collect_images(args.images):
        res = matcher(path)
        if res is None:
            print(f"{path.name}: NO MATCH")
            continue
        res["image"] = str(path)
        results.append(res)
        guesses = ", ".join(f"{c} {p:.0%}" for c, p in res["top3"])
        print(f"{path.name}: {res['copy_code']} ({res['confidence']:.0%}, {res['method']}) | top 3: {guesses}")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"Saved {len(results)} matches to {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
