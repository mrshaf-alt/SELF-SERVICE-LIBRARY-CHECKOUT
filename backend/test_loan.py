"""Automatic checks for the backend. Run: python test_loan.py
Uses a temporary database, so it never touches library.db."""
import io
import os
import shutil
import tempfile
from datetime import date, timedelta

from PIL import Image

tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
tmp.close()
photo_dir = tempfile.mkdtemp()
os.environ["LIBRARY_DB"] = tmp.name          # must be set before importing database
os.environ["LIBRARY_PHOTOS"] = photo_dir     # test photos never touch backend/photos


def fake_photo(size=(400, 500), fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 180, 160)).save(buffer, fmt)
    return buffer.getvalue()


PHOTO = fake_photo()

import database as db
import loan_logic as loans

db.initialize_database()
db.add_staff("staff1", "staffpass", "Test Staff")
STAFF = 1

# catalogue
ok, _ = db.add_book("BK001", "Intro to Data Science", "A. Author", "9780000000001", "1", "BK001-A")
assert ok
ok, _ = db.add_book("BK001", "Duplicate", "", "", "", "BK001-A")
assert not ok, "duplicate book should be rejected"
ok, _ = db.add_copy("BK001", "BK001-B")
assert ok

# registration and card approval
# every detail is required
DETAILS = ("ada@example.com", "0801 234 5678", "12 Library Road, Abuja")
assert not db.register_user("ada", "pass123", "", *DETAILS, PHOTO)[0], "full name is required"
assert not db.register_user("ada", "pass123", "Ada Test", "", *DETAILS[1:], PHOTO)[0], "email is required"
assert not db.register_user("ada", "pass123", "Ada Test", DETAILS[0], "", DETAILS[2], PHOTO)[0], "phone is required"
assert not db.register_user("ada", "pass123", "Ada Test", *DETAILS[:2], " ", PHOTO)[0], "address is required"
assert not db.register_user("ada", "pass123", "Ada Test", "not-an-email", *DETAILS[1:], PHOTO)[0]
assert not db.register_user("ada", "pass123", "Ada Test", DETAILS[0], "12ab", DETAILS[2], PHOTO)[0]
ok, msg, _ = db.register_user("ada", "pass123", "Ada Test", *DETAILS, None)
assert not ok and "photograph" in msg, "passport photo is required"
assert not db.register_user("ada", "pass123", "Ada Test", *DETAILS, b"not an image")[0]
assert not db.register_user("ada", "pass123", "Ada Test", *DETAILS, fake_photo((50, 50)))[0], "tiny photo refused"

ok, _, info = db.register_user("ada", "pass123", "Ada Test", *DETAILS, fake_photo((3000, 4000), "JPEG"))
assert ok
saved = db.get_user(info["user_id"])
assert saved["phone"] == "08012345678" and saved["email"] == "ada@example.com"
stored = db.photo_file(saved["photo_path"])
assert stored is not None and max(Image.open(stored).size) == 600, "photo stored and shrunk"
ok, msg, _ = db.register_user("ada2", "pass123", "Ada Two", "ADA@example.com", *DETAILS[1:], PHOTO)
assert not ok and "email" in msg, "the same email cannot register twice"
uid, token = info["user_id"], info["qr_token"]
assert db.get_user_by_qr(token) is None, "pending card must be rejected"
ok, _, _ = loans.borrow_book(uid, "BK001-A")
assert not ok, "pending user cannot borrow"
db.set_user_status(STAFF, uid, "approved")
assert db.get_user_by_qr(token) is not None
assert db.get_user_by_qr("fake-token") is None, "unknown card must be rejected"

# borrow
start = date(2026, 12, 1)
ok, msg, due = loans.borrow_book(uid, "BK001-A", today=start)
assert ok and due == start + timedelta(days=14), msg
ok, _, _ = loans.borrow_book(uid, "BK001-A", today=start)
assert not ok, "cannot borrow a copy that is on loan"
ok, _, _ = loans.borrow_book(uid, "NOPE-A", today=start)
assert not ok, "unknown copy must be rejected"

# renew
ok, _, new_due = loans.renew_loan(1, today=start)
assert ok and new_due == start + timedelta(days=28)

# return on time: no fine
ok, _, fine = loans.return_book("BK001-A", today=start + timedelta(days=20))
assert ok and fine == 0.0

# late return: 10 days late, 1 day grace, 100 per day -> 900
loans.borrow_book(uid, "BK001-B", today=start)
due_b = start + timedelta(days=14)
ok, msg, fine = loans.return_book("BK001-B", today=due_b + timedelta(days=10))
assert ok and fine == 900.0, (msg, fine)

# fine cap: 100 days late -> capped at max_fine (2000)
loans.borrow_book(uid, "BK001-A", today=start)
ok, _, fine = loans.return_book("BK001-A", today=start + timedelta(days=14 + 100))
assert fine == 2000.0

# waive
ok, _ = loans.waive_fine(STAFF, 1, "")
assert not ok, "waiver needs a reason"
ok, _ = loans.waive_fine(STAFF, 1, "Library closed for strike")
assert ok

# deactivated card is rejected
db.set_user_status(STAFF, uid, "deactivated")
assert db.get_user_by_qr(token) is None

# returning something not on loan
ok, _, _ = loans.return_book("BK001-A", today=start)
assert not ok

# ---------- login ----------
assert db.authenticate("staff1", "staffpass")[0] == "staff"
assert db.authenticate("ada", "pass123")[0] == "user"
assert db.authenticate(info["user_code"].lower(), "pass123")[0] == "user", "user code login is case-insensitive"
assert db.authenticate("ada", "wrong") == (None, None)
assert db.authenticate("nobody", "pass123") == (None, None)

# ---------- listings and fine payment ----------
db.set_user_status(STAFF, uid, "approved")
assert len(loans.get_all_loans()) == 3
assert len(loans.get_fines(user_id=uid)) == 2
unpaid = loans.get_fines(status="unpaid")
assert len(unpaid) == 1 and unpaid[0]["amount"] == 2000.0, "fine 1 (900) was waived above"
ok, _ = loans.record_fine_payment(unpaid[0]["id"])
assert ok and loans.get_fines(status="unpaid") == []
ok, _ = loans.record_fine_payment(unpaid[0]["id"])
assert not ok, "cannot pay a fine twice"

# ---------- vision matches ----------
db.add_book("BK002", "Second Book", "B. Author", "", "2", "BK002-A")
high = {"copy_code": "BK002-A", "confidence": 0.93, "top3": [["BK002-A", 0.93], ["BK001-A", 0.04], ["BK001-B", 0.02]]}
ok, _, status = loans.checkout_from_match(uid, high, today=start)
assert ok and status == "borrowed", "confident match is logged as a loan"

low = {"copy_code": "BK001-A", "confidence": 0.54, "top3": [["BK001-A", 0.54], ["BK001-B", 0.29], ["BK002-A", 0.11]]}
ok, _, status = loans.checkout_from_match(uid, low, today=start)
assert ok and status == "flagged", "uncertain match goes to staff, never logged silently"
flags = loans.get_flagged_checkouts()
assert len(flags) == 1 and flags[0]["title_1"] == "Intro to Data Science"
assert loans.get_all_loans()[0]["copy_code"] == "BK002-A", "flagging did not create a loan"

ok, _ = loans.confirm_flagged_checkout(STAFF, flags[0]["id"], "BK001-B", today=start)
assert ok and loans.get_flagged_checkouts() == []
newest = loans.get_all_loans()[0]
assert newest["copy_code"] == "BK001-B"
ok, _ = loans.confirm_flagged_checkout(STAFF, flags[0]["id"], "BK001-A", today=start)
assert not ok, "a flag can only be confirmed once"

loans.flag_checkout(uid, [["BK001-A", 0.4]])
flag_id = loans.get_flagged_checkouts()[0]["id"]
ok, _ = loans.reject_flagged_checkout(STAFF, flag_id, "")
assert not ok, "rejecting needs a reason"
ok, _ = loans.reject_flagged_checkout(STAFF, flag_id, "Test scan")
assert ok and loans.get_flagged_checkouts() == []

actions = [row["action"] for row in db.get_audit_log()]
assert "confirm_match" in actions and "reject_match" in actions and "waive_fine" in actions

# ---------- settings: checked, audited, and the book limit ----------
for key, bad in (("loan_days", 0), ("loan_days", 2.5), ("fine_per_day", -5), ("match_threshold", 1.2),
                 ("max_loans", "abc"), ("no_such_setting", 3)):
    assert not db.set_setting(STAFF, key, bad)[0], (key, bad)
assert db.set_setting(STAFF, "loan_days", 21)[0] and db.get_settings()["loan_days"] == 21
assert any(r["action"] == "change_setting" and r["details"] == "14 -> 21" for r in db.get_audit_log()), \
    "the audit log keeps the old and new value"
db.set_setting(STAFF, "loan_days", 14)

db.add_book("BK090", "Limit One", "", "", "9", "BK090-A")
db.add_book("BK091", "Limit Two", "", "", "9", "BK091-A")
held = len([l for l in loans.get_user_loans(uid) if not l["return_date"]])
db.set_setting(STAFF, "max_loans", held + 1)
assert loans.borrow_book(uid, "BK090-A", today=start)[0], "one more is allowed"
ok, message, _ = loans.borrow_book(uid, "BK091-A", today=start)
assert not ok and "most allowed" in message, message
loans.return_book("BK090-A", today=start)
assert loans.borrow_book(uid, "BK091-A", today=start)[0], "after a return, borrowing works again"

os.remove(tmp.name)
shutil.rmtree(photo_dir)
print("All checks passed")
