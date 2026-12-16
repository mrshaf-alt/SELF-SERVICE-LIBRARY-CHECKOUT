"""Kiosk pipeline: one photo of the books -> each book found -> named -> loan or staff review.

    photo -> BookDetector (YOLO boxes, one crop per book)
          -> matcher (FusionMatcher: Barcode/ISBN + CLIP + rotated OCR if indexed, else OCR)
          -> checkout_bridge.process (confident = loan; unsure = flagged for staff with the crop)

Every heavy part is optional. With no YOLO weights the whole photo is treated as one book;
with no matcher installed the kiosk says so and offers the manual copy list instead.
"""
import inspect
import shutil
import sys
import tempfile
from pathlib import Path

VISION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VISION_DIR.parent
if str(VISION_DIR) not in sys.path:
    sys.path.insert(0, str(VISION_DIR))

import checkout_bridge as bridge  # noqa: E402  (also puts backend/ on the path)

WEIGHTS_DIR = REPO_ROOT / "weights"
WEIGHT_FILES = ("book_detector_v6_best.pt", "book_detector_v5_best.pt", "book_detector_v4_best.pt", "book_detector_v3_best.pt", "book_detector_v2_best.pt")


def find_weights():
    """Newest detector weights in weights/, or None."""
    for name in WEIGHT_FILES:
        if (WEIGHTS_DIR / name).is_file():
            return WEIGHTS_DIR / name
    return None


class BookDetector:
    """Wraps YOLO. detect(image) returns one PIL crop per book, top of the stack first."""

    def __init__(self, weights, confidence=0.35):
        from ultralytics import YOLO
        self.model = YOLO(str(weights))
        self.weights = Path(weights)
        self.confidence = confidence

    def detect(self, image):
        result = self.model.predict(image, conf=self.confidence, verbose=False)[0]
        boxes = sorted((tuple(int(v) for v in box) for box in result.boxes.xyxy.tolist()),
                       key=lambda box: box[1])                      # top to bottom
        return [image.crop(box) for box in boxes if box[2] > box[0] and box[3] > box[1]]


def load_detector():
    """Returns (detector or None, a short message for the setup panel)."""
    weights = find_weights()
    if weights is None:
        return None, "No detector weights in weights/ - each photo is treated as one book."
    try:
        return BookDetector(weights), f"YOLO detector: {weights.name}"
    except ImportError:
        return None, "ultralytics is not installed - each photo is treated as one book."


def load_matcher(db_path=None):
    """Returns (matcher or None, kind, message).
    Prefers FusionMatcher (Barcode + CLIP + optional OCR tie-breaker), then ImageMatcher, then OCR.
    Note: live copy availability is refreshed on every checkout_photo() call so cached matchers never go stale.
    """
    catalogue = bridge.load_catalogue(db_path, include_all=True)
    try:
        import matcher as fusion
        if fusion.DEFAULT_INDEX.is_file():
            embedder = fusion.ClipEmbedder()
            try:
                ocr_fn = fusion.EasyOcrReader(gpu=False)
                ocr_note = " + OCR tie-breaker"
            except ImportError:
                ocr_fn = None
                ocr_note = ""
            fm = fusion.FusionMatcher(
                catalogue,
                embedder=embedder,
                index=fusion.DEFAULT_INDEX,
                available=None,  # refreshed per checkout_photo() call
                ocr_fn=ocr_fn,
            )
            return fm, "fusion", f"Fusion matcher (Barcode + CLIP{ocr_note}) with reference photos"
    except ImportError:
        pass
    try:
        import image_matcher
        if image_matcher.DEFAULT_INDEX.is_file():
            im = image_matcher.ImageMatcher(image_matcher.ClipEmbedder(), available=None)
            return im, "image", "Image matcher (CLIP) with reference photos"
    except ImportError:
        pass
    try:
        return bridge.OcrMatcher(catalogue), "ocr", "OCR matcher (reads cover text) - image matcher not set up"
    except ImportError:
        return None, None, "No matcher installed (open_clip or easyocr) - use the manual list."


def _run_matcher(matcher, image_path, available):
    """Call matcher with live `available` set if supported; gracefully fall back otherwise."""
    try:
        params = inspect.signature(matcher).parameters
        if "available" in params:
            return matcher(image_path, available=available)
    except (TypeError, ValueError):
        pass
    # Support older ImageMatcher instances that store `.available` as an attribute
    if hasattr(matcher, "available"):
        matcher.available = available
    return matcher(image_path)


def checkout_photo(user_id, image, detector, matcher, db_path=None):
    """Find, name and check out every book in one photo. Returns a list of result dictionaries:
    {"item", "status" ('borrowed', 'flagged', 'refused', 'no_text', or 'no_books'), "message", "match"}."""
    crops = detector.detect(image) if detector else [image]
    if not crops:
        return [{"item": "photo", "status": "no_books", "message": "No books found. Move them closer and retake."}]

    # Match against the full catalogue (including on-loan copies) so scanning an already-borrowed book
    # is recognized accurately and refused with a clear message instead of mis-matching another title.
    folder = Path(tempfile.mkdtemp(prefix="kiosk-"))
    items = []
    for number, crop in enumerate(crops, start=1):
        path = folder / f"book_{number}.png"
        crop.convert("RGB").save(path)
        items.append((f"Book {number}", _run_matcher(matcher, path, None), path))
    try:
        return bridge.process(user_id, items, db_path=db_path)   # flagged crops are copied to backend/crops
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _open_loan(copy_code, db_path=None):
    """(borrower user id, due date) of the open loan on a copy, or None if it is not on loan."""
    connection = bridge.db.get_connection(db_path)
    try:
        row = connection.execute(
            "SELECT loans.user_id, loans.due_date FROM loans JOIN copies ON copies.id = loans.copy_id "
            "WHERE copies.copy_code = ? AND loans.return_date IS NULL", (copy_code,)).fetchone()
    finally:
        connection.close()
    return (row["user_id"], row["due_date"]) if row else None


def return_photo(user_id, image, detector, matcher, db_path=None):
    """Find and name every book in one photo and return the ones this student has on loan.
    Returns a list of result dictionaries:
    {"item", "status", "message", "match", "copy_code"} where status is
    'returned'  - matched with confidence and returned (late returns get their fine),
    'unsure'    - not confident; "copy_code" is the student's own loan it most likely is, to confirm,
    'refused'   - the book is not on loan to this student (another student's, or not on loan at all),
    'no_text' / 'no_books' - nothing could be read or found."""
    crops = detector.detect(image) if detector else [image]
    if not crops:
        return [{"item": "photo", "status": "no_books", "message": "No books found. Move them closer and retake."}]
    threshold = bridge.db.get_setting("match_threshold", db_path)
    own = {row["copy_code"] for row in bridge.loans.get_user_loans(user_id, db_path) if row["return_date"] is None}

    folder = Path(tempfile.mkdtemp(prefix="kiosk-return-"))
    results = []
    try:
        for number, crop in enumerate(crops, start=1):
            label = f"Book {number}"
            path = folder / f"book_{number}.png"
            crop.convert("RGB").save(path)
            match = _run_matcher(matcher, path, None)           # whole catalogue, so other books are recognised
            if match is None:
                results.append({"item": label, "status": "no_text", "match": None, "copy_code": None,
                                "message": "No readable text. Retake the photo or choose the book from your list."})
                continue
            code = match["copy_code"]
            if match["confidence"] >= threshold:
                if code in own:
                    ok, message, _ = bridge.loans.return_book(code, db_path=db_path)
                    own.discard(code)
                    results.append({"item": label, "status": "returned" if ok else "refused", "match": match,
                                    "copy_code": code, "message": message})
                elif _open_loan(code, db_path):
                    results.append({"item": label, "status": "refused", "match": match, "copy_code": code,
                                    "message": "This book is on loan to another student. Please hand it to library staff."})
                else:
                    results.append({"item": label, "status": "refused", "match": match, "copy_code": code,
                                    "message": "This book is not on loan. Please leave it on the returns shelf for staff."})
                continue
            # not confident: suggest the student's own loan it most likely is, for them to confirm
            guess = next((c for c, _ in (match.get("top3") or []) if c in own), None)
            if guess is None and own:
                narrowed = _run_matcher(matcher, path, set(own))
                guess = narrowed["copy_code"] if narrowed and narrowed.get("copy_code") in own else None
            if guess:
                results.append({"item": label, "status": "unsure", "match": match, "copy_code": guess,
                                "message": "Not completely sure which book this is. Please confirm below."})
            else:
                results.append({"item": label, "status": "no_text", "match": match, "copy_code": None,
                                "message": "Could not recognise this book. Choose it from your list below."})
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return results
