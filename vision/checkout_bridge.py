"""Checkout bridge: turns book photos from the camera into loans or staff-review flags.

Flow for each cropped book photo:
    crop  ->  matcher (names the book, with a confidence)  ->  backend
    confident (at or above the match_threshold setting)   ->  loan logged
    not sure                                               ->  row in flagged_checkouts for staff

Matchers (--matcher):
    ocr   (default) reads the cover/spine text with EasyOCR and compares it with the catalogue
          in the backend database. Works today, but is weak on worn or sideways text.
    image compares the crop with reference photos of every copy (image_matcher.py). Build its
          index first: python vision/image_matcher.py build <reference photos folder>
    --matches FILE reads matches already made by another program,
          in the agreed format: {"copy_code": "BK001-A", "confidence": 0.93, "top3": [["BK001-A", 0.93], ...]}

Examples (run from the repo root):
    # see what would happen, without logging anything
    python vision/checkout_bridge.py --user LIB1A2B3C --dry-run crops/book_1.png crops/book_2.png

    # log loans for every crop saved by live_book_detector.py (press S there)
    python vision/checkout_bridge.py --user LIB1A2B3C C:/Users/me/AppData/Local/Temp/book-crops-abc123

    # use matches produced by another matcher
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
def load_catalogue(db_path=None, include_all=False):
    """Copies that can be borrowed, with the text used to recognise them: title, author and edition
    (exactly as printed, e.g. "Third Edition", so covers that show it tell editions apart). The ISBN is
    kept apart: covers rarely show it, so it is used only as an exact match (see rank_catalogue)."""
    entries = []
    for row in db.get_books(db_path):
        if not include_all and row["copy_status"] != "available":
            continue
        code = row["copy_code"]
        book_id = row["book_id"] if "book_id" in row.keys() else (code.split("-", 1)[0] if "-" in code else "")
        entries.append({
            "copy_code": code,
            "book_id": book_id,
            "title": row["title"] or "",
            "author": row["author"] or "",
            "edition": row["edition"] or "",
            "isbn": re.sub(r"[^0-9X]", "", (row["isbn"] or "").upper()),
            "text": " ".join(str(row[col] or "") for col in ("title", "author", "edition")).strip(),
        })
    return entries


# if the best and second-best guesses are closer than this, the match is never treated as confident
AMBIGUOUS_GAP = 0.15


def text_score(ocr_text, catalogue_text):
    """0 to 1. Averages two fuzzy scores: token_set forgives extra words read off the cover,
    token_sort penalises text that covers only part of the entry (for example the author's name alone)."""
    from rapidfuzz import fuzz
    return (fuzz.token_set_ratio(ocr_text, catalogue_text) + fuzz.token_sort_ratio(ocr_text, catalogue_text)) / 200


ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
            "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12}


def edition_numbers(text):
    """Edition numbers mentioned in text, whatever the style: 'Third Edition', '3rd Edition', '3rd ed.'
    all give {3}. Returns an empty set if no edition is mentioned."""
    text = (text or "").lower()
    if not re.search(r"\bed(ition|n|\.|\b)", text):
        return set()
    numbers = {ORDINALS[word] for word in re.findall(r"[a-z]+", text) if word in ORDINALS}
    numbers |= {int(n) for n in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)\b", text)}
    return numbers


def rank_catalogue(ocr_text, catalogue):
    """Compare OCR text with every catalogue entry. Returns a match in the agreed format:
    {"copy_code", "confidence" (0 to 1), "top3": [[copy_code, score], ...]}, or None if no text.
    When the top two guesses are within AMBIGUOUS_GAP of each other (look-alike books, such as two
    by the same author), confidence is capped below any sensible threshold so staff decide, unless
    the edition read from the cover matches the top guess and not the runner-up."""
    text = (ocr_text or "").lower().strip()
    if not text or not catalogue:
        return None
    # an ISBN read off the book that belongs to exactly one copy on the shelf is proof enough
    digits = re.sub(r"(?<=\d)[\s-](?=\d)", "", text.upper())
    read_isbns = set(re.findall(r"\b97[89]\d{10}\b|\b\d{9}[\dX]\b", digits))
    by_isbn = [entry["copy_code"] for entry in catalogue if entry.get("isbn") and entry["isbn"] in read_isbns]
    if len(by_isbn) == 1:
        return {"copy_code": by_isbn[0], "confidence": 1.0, "top3": [[by_isbn[0], 1.0]], "isbn_match": True}
    editions = {entry["copy_code"]: entry.get("edition", "") for entry in catalogue}
    scored = sorted(((text_score(text, entry["text"].lower()), entry["copy_code"]) for entry in catalogue),
                    reverse=True)
    top3 = [[code, round(score, 3)] for score, code in scored[:3]]
    confidence = top3[0][1]
    if len(top3) > 1 and confidence - top3[1][1] < AMBIGUOUS_GAP:
        read = edition_numbers(text)
        best, runner_up = edition_numbers(editions[top3[0][0]]), edition_numbers(editions[top3[1][0]])
        decided_by_edition = bool(read & best) and not (read & runner_up)
        if not decided_by_edition:
            confidence = min(confidence, 0.5)
    return {"copy_code": top3[0][0], "confidence": round(confidence, 3), "top3": top3}


class OcrMatcher:
    """Reads text from a crop with EasyOCR and ranks the catalogue. Uses fast_ocr: the most likely
    direction first (sideways for spines, upright for covers), stopping once a reading is clear."""

    def __init__(self, catalogue, gpu=False, reader=None):
        if reader is None:
            import easyocr  # imported here so --matches mode works without EasyOCR installed
            reader = easyocr.Reader(["en"], gpu=gpu)
        self.reader = reader            # one reader for every book: loading it is the slow part
        self.catalogue = catalogue

    def read_texts(self, image_path):
        import fast_ocr
        from PIL import Image, UnidentifiedImageError
        try:
            image = Image.open(image_path)
        except (OSError, UnidentifiedImageError):
            return []
        return fast_ocr.read_book(self.reader, image)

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
        if match["confidence"] >= threshold:
            conn = db.get_connection(db_path)
            try:
                copy_row = conn.execute(
                    "SELECT c.status, l.user_id AS borrower_id, l.due_date "
                    "FROM copies c "
                    "LEFT JOIN loans l ON l.copy_id = c.id AND l.return_date IS NULL "
                    "WHERE c.copy_code = ?",
                    (match["copy_code"],),
                ).fetchone()
            finally:
                conn.close()
            if copy_row is not None and copy_row["status"] != "available":
                if copy_row["borrower_id"] == user_id:
                    due = copy_row["due_date"] or "soon"
                    msg = f"You have already borrowed this book (due {due}). Please bring it to library staff to return it."
                else:
                    msg = "This book has already been borrowed by another student. Please see library staff."
                results.append({"item": label, "status": "refused", "match": match, "message": msg})
                continue
        ok, message, status = loans.checkout_from_match(user_id, match, image_path=stored, db_path=db_path)
        results.append({"item": label, "status": status, "match": match, "message": message, "crop_image": stored})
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
