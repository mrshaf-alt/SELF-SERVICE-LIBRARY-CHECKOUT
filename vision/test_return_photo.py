"""Checks for returning books by photo at the kiosk (kiosk_pipeline.return_photo). Run from the repo root:
    python vision/test_return_photo.py
Uses a temporary database and a stand-in detector and matcher (no camera or AI models needed)."""
import io
import os
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

work = Path(tempfile.mkdtemp(prefix="kiosk-return-"))
os.environ["LIBRARY_DB"] = str(work / "test.db")
os.environ["LIBRARY_PHOTOS"] = str(work / "photos")
os.environ["LIBRARY_CROPS"] = str(work / "crops")
VISION_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(VISION_DIR))
sys.path.insert(0, str(VISION_DIR.parent / "backend"))

import kiosk_pipeline as kp  # noqa: E402
from checkout_bridge import db, loans  # noqa: E402


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (300, 360), (150, 120, 90)).save(buffer, "JPEG")
    return buffer.getvalue()


class Detector:
    """Pretends to find one crop per scripted answer."""
    def __init__(self, count):
        self.count = count

    def detect(self, image):
        return [image] * self.count


class Matcher:
    """Answers from a script, one answer per crop; records the 'available' sets it was asked with."""
    def __init__(self, answers, narrowed=None):
        self.answers, self.narrowed, self.calls = list(answers), narrowed, []

    def __call__(self, image_path, available=None):
        self.calls.append(available)
        if available is not None:                 # the narrowed second look among the student's own loans
            return self.narrowed
        return self.answers.pop(0)


def match(code, confidence, top3=None):
    return {"copy_code": code, "confidence": confidence, "top3": top3 or [[code, confidence]]}


try:
    db.initialize_database()
    db.add_staff("desk", "deskpass1", "Desk Librarian")
    staff = db.get_staff(username="desk")["id"]
    for n, title in ((1, "Public Relations Strategy"), (2, "Childhood and Child Labour"),
                     (3, "Gwaidayara"), (4, "Dan Agwai Da Kura")):
        db.add_book(f"BK00{n}", title, "Author", "", "Shelf 1", f"BK00{n}-A")
    ok, _, amina = db.register_student(staff, "Amina Bello", "amina@example.com", "08031234567", "Abuja", photo())
    ok2, _, musa = db.register_student(staff, "Musa Ali", "musa@example.com", "08030000000", "Abuja", photo())
    assert ok and ok2
    amina, musa = amina["user_id"], musa["user_id"]
    today = date.today()
    assert loans.borrow_book(amina, "BK001-A", today=today - timedelta(days=20))[0]   # will be 6 days late
    assert loans.borrow_book(amina, "BK002-A")[0]
    assert loans.borrow_book(musa, "BK003-A")[0]
    image = Image.new("RGB", (400, 300))

    # 1. confident match of her own late book -> returned with the fine; another student's book -> refused
    #    (whole catalogue is searched first, so other books are recognised and not mistaken for hers)
    m = Matcher([match("BK001-A", 0.95), match("BK003-A", 0.93), match("BK004-A", 0.91)])
    out = kp.return_photo(amina, image, Detector(3), m)
    assert [r["status"] for r in out] == ["returned", "refused", "refused"], out
    assert "late" in out[0]["message"] and m.calls[0] is None
    assert "another student" in out[1]["message"] and "not on loan" in out[2]["message"]
    open_codes = {r["copy_code"] for r in loans.get_user_loans(amina) if r["return_date"] is None}
    assert open_codes == {"BK002-A"}, open_codes
    assert any(f["amount"] == 500 for f in loans.get_fines(user_id=amina)), "late fine recorded"
    assert {r["copy_code"] for r in loans.get_user_loans(musa) if r["return_date"] is None} == {"BK003-A"}
    history = [(h["action"], h["by_whom"]) for h in db.get_user_history(amina)]
    assert ("return", "Kiosk / self-service") in history, history

    # 2. not confident, but her loan is among the guesses -> 'unsure' with that copy to confirm, nothing returned yet
    m = Matcher([match("BK004-A", 0.41, [["BK004-A", 0.41], ["BK002-A", 0.38]])])
    out = kp.return_photo(amina, image, Detector(1), m)
    assert out[0]["status"] == "unsure" and out[0]["copy_code"] == "BK002-A", out
    assert {r["copy_code"] for r in loans.get_user_loans(amina) if r["return_date"] is None} == {"BK002-A"}

    # 3. not confident and not among the guesses -> a second look among her own loans suggests one
    m = Matcher([match("BK004-A", 0.30)], narrowed=match("BK002-A", 0.6))
    out = kp.return_photo(amina, image, Detector(1), m)
    assert out[0]["status"] == "unsure" and out[0]["copy_code"] == "BK002-A" and m.calls[-1] == {"BK002-A"}, out

    # 4. nothing readable, and no books in the photo
    out = kp.return_photo(amina, image, Detector(1), Matcher([None]))
    assert out[0]["status"] == "no_text"
    assert kp.return_photo(amina, image, Detector(0), Matcher([]))[0]["status"] == "no_books"

    # 5. no detector installed: the whole photo is treated as one book
    out = kp.return_photo(amina, image, None, Matcher([match("BK002-A", 0.97)]))
    assert out[0]["status"] == "returned" and not [r for r in loans.get_user_loans(amina) if r["return_date"] is None]
    print("All return-by-photo checks passed")
finally:
    shutil.rmtree(work, ignore_errors=True)
