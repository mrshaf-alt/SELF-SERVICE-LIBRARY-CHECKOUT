"""Kiosk pipeline: one photo of the books -> each book found -> named -> loan or staff review.

    photo -> BookDetector (YOLO boxes, one crop per book)
          -> matcher (image matcher if its index is built, else OCR)
          -> checkout_bridge.process (confident = loan; unsure = flagged for staff with the crop)

Every heavy part is optional. With no YOLO weights the whole photo is treated as one book;
with no matcher installed the kiosk says so and offers the manual copy list instead.
"""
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
WEIGHT_FILES = ("book_detector_v3_best.pt", "book_detector_v2_best.pt")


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


def load_matcher():
    """Returns (matcher or None, kind, message). Prefers the image matcher, then OCR."""
    catalogue = bridge.load_catalogue()
    available = {entry["copy_code"] for entry in catalogue}
    try:
        import image_matcher
        if image_matcher.DEFAULT_INDEX.is_file():
            matcher = image_matcher.ImageMatcher(image_matcher.ClipEmbedder(), available=available)
            return matcher, "image", "Image matcher (CLIP) with reference photos"
    except ImportError:
        pass
    try:
        return bridge.OcrMatcher(catalogue), "ocr", "OCR matcher (reads cover text) - image matcher not set up"
    except ImportError:
        return None, None, "No matcher installed (open_clip or easyocr) - use the manual list."


def checkout_photo(user_id, image, detector, matcher, db_path=None):
    """Find, name and check out every book in one photo. Returns a list of result dictionaries:
    {"item", "status" ('borrowed', 'flagged', 'refused' or 'no_text'), "message", "match"}."""
    crops = detector.detect(image) if detector else [image]
    if not crops:
        return [{"item": "photo", "status": "no_books", "message": "No books found. Move them closer and retake."}]
    folder = Path(tempfile.mkdtemp(prefix="kiosk-"))
    items = []
    for number, crop in enumerate(crops, start=1):
        path = folder / f"book_{number}.png"
        crop.convert("RGB").save(path)
        items.append((f"Book {number}", matcher(path), path))
    try:
        return bridge.process(user_id, items, db_path=db_path)   # flagged crops are copied to backend/crops
    finally:
        shutil.rmtree(folder, ignore_errors=True)
