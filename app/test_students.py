"""Checks for staff-registered students and their records. Run from the repo root:
    python app/test_students.py
Uses a temporary database and folders."""
import io
import os
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

work = Path(tempfile.mkdtemp())
os.environ["LIBRARY_DB"] = str(work / "test.db")       # must be set before the backend is imported
os.environ["LIBRARY_PHOTOS"] = str(work / "photos")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import db_helper  # noqa: E402
from db_helper import db, loans  # noqa: E402
import library_card  # noqa: E402


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (300, 360), (150, 120, 90)).save(buffer, "JPEG")
    return buffer.getvalue()


db.initialize_database()
db.add_staff("DESK1", "deskpass1", "Desk Librarian")
desk = db.get_staff(username="DESK1")["id"]
db.add_book("BK004", "Public Relations Strategy", "Sandra Oliver", "", "Shelf 1", "BK004-A", edition="Third Edition")
db.add_book("BK010", "Childhood and Child Labour", "Jane Humphries", "", "Shelf 2", "BK010-A")

# ---------- staff register a student: approved at once, card works at once ----------
assert not db_helper.register_student(desk, "Amina Bello", "amina@example.com", "08031234567",
                                      "14 Gimbiya Street, Garki, Abuja", None)[0], "a passport photo is required"
ok, message, sid = db_helper.register_student(desk, "Amina Bello", "Amina@Example.com", "0803 123 4567",
                                              "14 Gimbiya Street, Garki, Abuja", photo())
assert ok and "Library ID" in message, message
again = db_helper.register_student(desk, "Someone Else", "amina@example.com", "08030000000", "1 Road, Abuja", photo())
assert not again[0] and "already registered" in again[1], again
student = db.get_user(sid)
assert student["status"] == "approved", "staff registration approves at once"
card = db_helper.get_card_png(sid)
assert db.get_user_by_qr(library_card.read_card(card))["id"] == sid, "the printed card signs the student in"
assert db.authenticate("amina@example.com", "anything")[0] is None, "students have no password sign-in"

# ---------- search ----------
for query in ("amina", student["user_code"].lower(), "0803123", "example.com"):
    assert [s["id"] for s in db_helper.find_students(query)] == [sid], query
assert db_helper.find_students("nobody") == []

# ---------- borrow at the kiosk, return late at the desk, pay at the desk ----------
today = date.today()
assert loans.borrow_book(sid, "BK004-A", today=today - timedelta(days=20))[0]           # kiosk, no staff
assert db_helper.desk_borrow(desk, sid, "BK010-A")[0]                                  # at the desk
ok, message = db_helper.desk_return(desk, "BK004-A")                                   # 6 days late
assert ok and "late" in message, message
record = db_helper.get_student_record(sid)
assert [l["copy_code"] for l in record["on_loan"]] == ["BK010-A"]
assert [l["copy_code"] for l in record["returned"]] == ["BK004-A"]
fine = record["fines"][0]
assert fine["status"] == "unpaid" and fine["amount_ngn"] == 500.0, fine                # (6 - 1) x 100
assert db_helper.desk_fine_paid(desk, fine["id"])[0]
assert db_helper.desk_renew(desk, record["on_loan"][0]["id"])[0]

# ---------- the record's history says what happened and who did it ----------
history = db_helper.get_student_record(sid)["history"]
actions = [(h["action"], h["by_whom"]) for h in history][::-1]                         # oldest first
assert actions[0] == ("register_student", "DESK1"), actions
assert ("borrow", "Kiosk / self-service") in actions and ("borrow", "DESK1") in actions
assert ("return", "DESK1") in actions and ("fine_paid", "DESK1") in actions and ("renew", "DESK1") in actions
kiosk_borrow = next(h for h in history if h["action"] == "borrow" and h["by_whom"] == "Kiosk / self-service")
assert "BK004-A" in kiosk_borrow["details"] and "library card" in kiosk_borrow["details"]
late_return = next(h for h in history if h["action"] == "return")
assert "6 days late" in late_return["details"] and "NGN 500" in late_return["details"]

listed = db_helper.find_students("amina")[0]
assert listed["books_on_loan"] == 1 and listed["unpaid_fines_ngn"] == 0

# ---------- deactivated students cannot borrow; the card stops working ----------
db_helper.update_user_approval(desk, sid, "deactivated")
assert not loans.borrow_book(sid, "BK004-A")[0]
assert db.get_user_by_qr(student["qr_token"]) is None
assert ("user_deactivated", "DESK1") in [(h["action"], h["by_whom"]) for h in db.get_user_history(sid)]

# ---------- desk checkout: staff scan the card, then a camera match lends the book under their name ----------
db_helper.update_user_approval(desk, sid, "approved")
assert db_helper.verify_card(db_helper.get_card_png(sid)) [0] == "ok"
blank = io.BytesIO(); Image.new("RGB", (200, 200), "white").save(blank, "PNG")
assert db_helper.verify_card(blank.getvalue())[0] == "no_card"
old_card = db_helper.get_card_png(sid)
db_helper.reissue_card(desk, sid)
assert db_helper.verify_card(old_card)[0] == "not_registered", "a replaced card is not accepted"
db_helper.update_user_approval(desk, sid, "deactivated")
result, row = db_helper.verify_card(db_helper.get_card_png(sid))
assert result == "inactive" and row["id"] == sid
db_helper.update_user_approval(desk, sid, "approved")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vision"))
import checkout_bridge  # noqa: E402
match = {"copy_code": "BK004-A", "confidence": 0.95, "top3": [["BK004-A", 0.95]]}
out = checkout_bridge.process(sid, [("Book 1", match, None)], staff_id=desk)
assert out[0]["status"] == "borrowed", out
desk_loan = [h for h in db.get_user_history(sid) if h["action"] == "borrow"][0]      # newest first
assert desk_loan["by_whom"] == "DESK1" and "at the desk" in desk_loan["details"], dict(desk_loan)

shutil.rmtree(work)
print("All student registration and record checks passed")
