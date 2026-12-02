"""Automatic checks for the backend. Run: python test_loan.py
Uses a temporary database, so it never touches library.db."""
import os
import tempfile
from datetime import date, timedelta

tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
tmp.close()
os.environ["LIBRARY_DB"] = tmp.name          # must be set before importing database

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
ok, _, info = db.register_user("ada", "pass123", "Ada Test")
assert ok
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

os.remove(tmp.name)
print("All checks passed")
