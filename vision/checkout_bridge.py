"""Checkout bridge: turns book photos from the camera into loans or staff-review flags.

Flow for each cropped book photo:
    crop  ->  matcher (names the book, with a confidence)  ->  backend
    confident (at or above the match_threshold setting)   ->  loan logged
    not sure                                               ->  row in flagged_checkouts for staff

Matchers (--matcher):
    fusion (recommended) Barcode/ISBN -> CLIP visual embeddings (4 rotations) -> rotated OCR tie-breaker.
    image  compares the crop with reference photos of every copy (image_matcher.py).
    ocr    reads cover/spine text with EasyOCR (all 4 rotations) and ranks the catalogue.
    --matches FILE reads matches already made by another program,
          in the agreed format: {"copy_code": "BK001-A", "confidence": 0.93, "top3": [["BK001-A", 0.93], ...]}

Examples (run from the repo root):
    python vision/checkout_bridge.py --user LIB1A2B3C --dry-run crops/book_1.png crops/book_2.png
    python vision/checkout_bridge.py --user LIB1A2B3C --matcher fusion crops/
    python vision/checkout_bridge.py --user LIB1A2B3C --matches matches.json

The borrower is identified by Library ID / username (--user) or by the token inside their QR card (--qr).
"""
import argparse
import json
import re
import shutil
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database as db  # noqa: E402
import loan_logic as loans  # noqa: E402

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp"}


# ---------- catalogue matching (pure functions, easy to test) ----------
def load_catalogue(db_path=None):
    """Copies that can be borrowed right now, with metadata and searchable text."""
    entries = []
    for row in db.get_books(db_path):
        if row["copy_status"] != "available":
            continue
        code = row["copy_code"]
        book_id = row["book_id"] if "book_id" in row.keys() else (code.split("-", 1)[0] if "-" in code else "")
        title = row["title"] or ""
        author = row["author"] or ""
        isbn = row["isbn"] or ""
        text = " ".join(str(v) for v in (title, author, isbn) if v).strip()
        entries.append({
            "copy_code": code,
            "book_id": book_id,
            "title": title,
            "author": author,
            "isbn": isbn,
            "text": text,
        })
    return entries


# if the best and second-best guesses are closer than this, the match is never treated as confident
AMBIGUOUS_GAP = 0.15


def text_score(ocr_text, catalogue_text):
    """0 to 1. Averages token_set (forgives extra cover words) and token_sort (coverage)."""
    try:
        from rapidfuzz import fuzz
        return (fuzz.token_set_ratio(ocr_text, catalogue_text) + fuzz.token_sort_ratio(ocr_text, catalogue_text)) / 200
    except ImportError:
        from difflib import SequenceMatcher
        ocr_tokens = sorted(set(re.findall(r"[a-z0-9]+", ocr_text.lower())))
        cat_tokens = sorted(set(re.findall(r"[a-z0-9]+", catalogue_text.lower())))
        if not ocr_tokens or not cat_tokens:
            return 0.0
        overlap = len(set(ocr_tokens) & set(cat_tokens)) / max(len(set(ocr_tokens)), len(set(cat_tokens)))
        seq = SequenceMatcher(None, " ".join(ocr_tokens), " ".join(cat_tokens)).ratio()
        return 0.5 * (overlap + seq)


def rank_catalogue(ocr_text, catalogue):
    """Compare OCR text with every catalogue entry. Returns a match in the agreed format:
    {"copy_code", "confidence" (0 to 1), "top3": [[copy_code, score], ...]}, or None if no text.
    When the top two guesses are within AMBIGUOUS_GAP of each other (look-alike books, such as two
    by the same author), confidence is capped below any sensible threshold so staff decide."""
    text = (ocr_text or "").lower().strip()
    if not text or not catalogue:
        return None
    scored = sorted(((text_score(text, entry["text"].lower()), entry["copy_code"]) for entry in catalogue),
                    reverse=True)
    top3 = [[code, round(score, 3)] for score, code in scored[:3]]
    confidence = top3[0][1]
    if len(top3) > 1 and confidence - top3[1][1] < AMBIGUOUS_GAP:
        confidence = min(confidence, 0.5)
    return {"copy_code": top3[0][0], "confidence": round(confidence, 3), "top3": top3}


class OcrMatcher:
    """Reads text from a crop with EasyOCR across all 4 orientations (0/90/180/270) and ranks the catalogue."""

    def __init__(self, catalogue, gpu=False):
        import easyocr  # imported here so --matches mode works without EasyOCR installed
        self.reader = easyocr.Reader(["en"], gpu=gpu)
        self.catalogue = catalogue

    def read_texts(self, image_path):
        import cv2
        image = cv2.imread(str(image_path))
        if image is None:
            return []
        rotations = (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE)
        texts = []
        for rotation in rotations:
            view = image if rotation is None else cv2.rotate(image, rotation)
            text = " ".join(self.reader.readtext(view, detail=0)).strip()
            if text:
                texts.append(text)
        return texts

    def read_text(self, image_path):
        texts = self.read_texts(image_path)
        return max(texts, key=len) if texts else ""

    def __call__(self, image_path, available=None):
        entries = self.catalogue
        if available is not None:
            avail = {c.upper() for c in available}
            entries = [e for e in entries if e["copy_code"].upper() in avail]
        best_match = None
        for text in self.read_texts(image_path):
            candidate = rank_catalogue(text, entries)
            if candidate and (best_match is None or candidate["confidence"] > best_match["confidence"]):
                best_match = candidate
        return best_match


# ---------- borrower ----------
def find_borrower(user=None, qr=None, db_path=None):
    """Return the user row, or exit with a clear message."""
    if qr:
        row = db.get_user_by_qr(qr, db_path)
        if row is None:
            raise SystemExit("Card not recognised or not approved. See library staff.")
        return row
    connection = db.get_connection(db_path)
    row = connection.execute("SELECT * FROM users WHERE username = ? OR UPPER(user_code) = UPPER(?)",
                             (user, user)).fetchone()
    connection.close()
    if row is None:
        raise SystemExit(f"No user with Library ID or username '{user}'.")
    return row


# ---------- processing ----------
def keep_crop(image_path):
    """Copy a crop into backend/crops so staff can see it later. Returns the stored name."""
    db.CROP_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex[:12]}{Path(image_path).suffix.lower()}"
    shutil.copy2(image_path, db.CROP_DIR / name)
    return name


def process(user_id, items, dry_run=False, db_path=None):
    """items = list of (label, match, image_path or None). Returns a list of result dictionaries."""
    threshold = db.get_setting("match_threshold", db_path)
    results = []
    for label, match, image_path in items:
        if match is None:
            results.append({"item": label, "status": "no_text",
                            "message": "No readable text. Retake the photo or ask staff."})
            continue
        if dry_run:
            would = "borrow" if match["confidence"] >= threshold else "flag for staff"
            results.append({"item": label, "status": f"dry_run: would {would}", "match": match,
                            "message": f"Best guess {match['copy_code']} ({match['confidence']:.0%})"})
            continue
        keep = image_path and Path(image_path).exists() and match["confidence"] < threshold
        stored = keep_crop(image_path) if keep else None
        ok, message, status = loans.checkout_from_match(user_id, match, image_path=stored, db_path=db_path)
        results.append({"item": label, "status": status, "match": match, "message": message})
    return results


def collect_images(paths):
    images = []
    for path in map(Path, paths):
        if path.is_dir():
            images += sorted(p for p in path.iterdir() if p.suffix.lower() in IMAGE_TYPES)
        elif path.suffix.lower() in IMAGE_TYPES:
            images.append(path)
        else:
            print(f"Skipping {path}: not a PNG or JPG image or a folder.")
    return images


def main(argv=None):
    parser = argparse.ArgumentParser(description="Turn book crops into loans or staff-review flags.")
    who = parser.add_mutually_exclusive_group(required=True)
    who.add_argument("--user", help="Borrower's Library ID (e.g. LIB1A2B3C) or username")
    who.add_argument("--qr", help="Token read from the borrower's QR card")
    parser.add_argument("images", nargs="*", help="Crop images, or folders of crops")
    parser.add_argument("--matches", type=Path, help="JSON file of matches from another matcher, instead of OCR")
    parser.add_argument("--dry-run", action="store_true", help="Show the decisions without logging anything")
    parser.add_argument("--matcher", choices=("fusion", "image", "ocr"), default="ocr",
                        help="fusion = Barcode + CLIP + OCR; image = CLIP only; ocr = EasyOCR only")
    parser.add_argument("--gpu", action="store_true", help="Let EasyOCR use the GPU")
    args = parser.parse_args(argv)

    db.initialize_database()
    borrower = find_borrower(args.user, args.qr)
    print(f"Borrower: {borrower['full_name']} ({borrower['user_code']}), status {borrower['status']}")

    if args.matches:
        data = json.loads(args.matches.read_text(encoding="utf-8"))
        data = data if isinstance(data, list) else [data]
        items = [(m.get("image", f"match {n}"), m, m.get("image")) for n, m in enumerate(data, start=1)]
    else:
        images = collect_images(args.images)
        if not images:
            parser.error("Give at least one crop image or folder, or use --matches.")
        catalogue = load_catalogue()
        available = {entry["copy_code"] for entry in catalogue}
        if args.matcher == "fusion":
            from matcher import ClipEmbedder, EasyOcrReader, FusionMatcher
            try:
                ocr_fn = EasyOcrReader(gpu=args.gpu)
            except ImportError:
                ocr_fn = None
            matcher = FusionMatcher(catalogue, embedder=ClipEmbedder(), available=available, ocr_fn=ocr_fn)
        elif args.matcher == "image":
            from image_matcher import ClipEmbedder, ImageMatcher
            matcher = ImageMatcher(ClipEmbedder(), available=available)
        else:
            matcher = OcrMatcher(catalogue, gpu=args.gpu)
        items = [(image.name, matcher(image), image) for image in images]

    for result in process(borrower["id"], items, dry_run=args.dry_run):
        print(f"{result['item']}: {result['status'].upper()} - {result['message']}")


if __name__ == "__main__":
    main()
