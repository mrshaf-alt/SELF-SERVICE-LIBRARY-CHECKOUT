"""Checks for library cards and the kiosk pipeline. Run from the repo root: python app/test_cards.py
Uses a temporary database and folders; YOLO and the matcher are replaced by stand-ins."""
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageEnhance

work = Path(tempfile.mkdtemp())
os.environ["LIBRARY_DB"] = str(work / "test.db")       # must be set before the backend is imported
os.environ["LIBRARY_PHOTOS"] = str(work / "photos")
os.environ["LIBRARY_CROPS"] = str(work / "crops")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vision")]

import library_card  # noqa: E402
import kiosk_pipeline  # noqa: E402
from kiosk_pipeline import bridge  # noqa: E402
from checkout_bridge import db, loans  # noqa: E402


def photo_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (300, 360), (140, 110, 90)).save(buffer, "JPEG")
    return buffer.getvalue()


db.initialize_database()
db.add_staff("staff1", "pw")
for code, title in (("BK001", "Restructuring for Corporate success"), ("BK004", "Public Relations Strategy")):
    db.add_book(code, title, "", "", "Shelf 1", f"{code}-A")
_, _, user = db.register_user("ada", "pw", "Ada Obi-Okonkwo Test", "ada@example.com", "08012345678",
                              "12 Library Road, Abuja", photo_bytes())
db.set_user_status(1, user["user_id"], "approved")
row = db.get_user(user["user_id"])

# ---------- the card ----------
png = library_card.make_card(row["full_name"], row["user_code"], row["qr_token"], db.photo_file(row["photo_path"]))
card = Image.open(io.BytesIO(png))
assert card.size == library_card.CARD_SIZE
assert library_card.read_card(png) == row["qr_token"], "the card's own QR reads back"

# a camera photo of the card: smaller, slightly turned, darker, on a desk
desk = Image.new("RGB", (1280, 960), (90, 70, 50))
held = ImageEnhance.Brightness(card.resize((700, 441)).rotate(8, expand=True, fillcolor=(90, 70, 50))).enhance(0.7)
desk.paste(held, (260, 230))
buffer = io.BytesIO()
desk.save(buffer, "JPEG", quality=80)
assert library_card.read_card(buffer.getvalue()) == row["qr_token"], "a photo of the card is read"

# a card without a photo still draws; a QR that is not a library card is ignored
assert library_card.make_card("No Photo", "LIBX", "tok", None)
import qrcode  # noqa: E402
assert library_card.read_card(qrcode.make("https://example.com").get_image()) is None
assert library_card.read_card(Image.new("RGB", (400, 300), "white")) is None

# ---------- lost card ----------
assert db.get_user_by_qr(row["qr_token"])["id"] == row["id"]
ok, _, new_token = db.reissue_qr_token(1, row["id"])
assert ok and new_token != row["qr_token"]
assert db.get_user_by_qr(row["qr_token"]) is None, "the old card stops working"
assert db.get_user_by_qr(new_token)["id"] == row["id"]
assert "reissue_card" in [r["action"] for r in db.get_audit_log()]
db.set_user_status(1, row["id"], "deactivated")
assert db.get_user_by_qr(new_token) is None, "a deactivated student's card does not work"
db.set_user_status(1, row["id"], "approved")

# ---------- kiosk pipeline (stand-ins for YOLO and the matcher) ----------
class TwoBooks:
    """Pretends YOLO found two books: the top and bottom halves of the photo."""
    def detect(self, image):
        w, h = image.size
        return [image.crop((0, h // 2, w, h)), image.crop((0, 0, w, h // 2))]

answers = iter([{"copy_code": "BK001-A", "confidence": 0.95, "top3": [["BK001-A", 0.95], ["BK004-A", 0.05]]},
                {"copy_code": "BK004-A", "confidence": 0.41, "top3": [["BK004-A", 0.41], ["BK001-A", 0.39]]}])
stack = Image.new("RGB", (640, 480), (200, 190, 170))
results = kiosk_pipeline.checkout_photo(row["id"], stack, TwoBooks(), lambda path: next(answers))
assert [r["status"] for r in results] == ["borrowed", "flagged"], results
assert loans.get_all_loans()[0]["copy_code"] == "BK001-A"
flag = loans.get_flagged_checkouts()[0]
assert (db.CROP_DIR / flag["image_path"]).exists(), "the unsure book's crop is kept for staff"

# no detector: the whole photo is one book; nothing found: a clear message
one = kiosk_pipeline.checkout_photo(row["id"], stack, None, lambda path: None)
assert one[0]["status"] == "no_text"

class NoBooks:
    def detect(self, image):
        return []
assert kiosk_pipeline.checkout_photo(row["id"], stack, NoBooks(), lambda p: None)[0]["status"] == "no_books"

# with no weights or matcher installed, the kiosk falls back without crashing
detector, note = kiosk_pipeline.load_detector()
assert detector is None and "treated as one book" in note
matcher, kind, note = kiosk_pipeline.load_matcher()
assert matcher is None or kind in ("image", "ocr")

shutil.rmtree(work)
print("All card and kiosk checks passed")
