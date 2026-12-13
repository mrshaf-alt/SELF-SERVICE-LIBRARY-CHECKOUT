"""Checks for email reminders and staff accounts. Run from the repo root: python app/test_reminders.py
Uses a temporary database and a stand-in mail server: no real email is sent."""
import io
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

work = Path(tempfile.mkdtemp())
os.environ["LIBRARY_DB"] = str(work / "test.db")       # must be set before the backend is imported
os.environ["LIBRARY_PHOTOS"] = str(work / "photos")
for name in ("SMTP_HOST", "SMTP_PORT", "SMTP_SENDER", "SMTP_APP_PASSWORD"):
    os.environ.pop(name, None)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import db_helper  # noqa: E402
import email_helper  # noqa: E402
from db_helper import db, loans  # noqa: E402


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (200, 200), (150, 120, 90)).save(buffer, "PNG")
    return buffer.getvalue()


# ---------- an older database gains the new staff columns without losing anyone ----------
old = sqlite3.connect(work / "test.db")
old.execute("CREATE TABLE staff (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, "
            "password_hash TEXT NOT NULL, full_name TEXT)")
old.execute("INSERT INTO staff (username, password_hash, full_name) VALUES ('OLD1', 'x$y', 'Old Staff')")
old.commit()
old.close()
db.initialize_database()
columns = [row["name"] for row in db.get_connection().execute("PRAGMA table_info(staff)")]
assert "email" in columns and "department" in columns
assert db.get_staff(username="OLD1")["full_name"] == "Old Staff"

# ---------- staff accounts ----------
db.add_staff("STAFF01", "staff123", "Head Librarian")
head = db.get_staff(username="STAFF01")["id"]
checks = [("", "longpassword", "Name"), ("ab", "longpassword", "Name"), ("STAFF02", "short", "Name"),
          ("STAFF02", "longpassword", ""), ("staff01", "longpassword", "Copy Cat")]
for username, password, name in checks:
    ok, message = db_helper.create_staff_account(head, username, password, name)
    assert not ok, (username, message)
assert not db_helper.create_staff_account(head, "STAFF02", "longpassword", "Ngozi", "not-an-email")[0]
ok, message = db_helper.create_staff_account(head, "STAFF02", "longpassword", "Ngozi Eze", "NGOZI@example.com",
                                             "Circulation desk")
assert ok, message
assert db.authenticate("STAFF02", "longpassword")[0] == "staff", "the new staff member can sign in"
listed = {s["username"]: s for s in db_helper.get_staff_list()}
assert listed["STAFF02"]["email"] == "ngozi@example.com" and listed["STAFF02"]["department"] == "Circulation desk"
assert "password_hash" not in listed["STAFF02"], "passwords are never listed"
assert "staff_created" in [r["action"] for r in db.get_audit_log()]

# ---------- who gets a reminder ----------
for code in ("BK001", "BK002", "BK003"):
    db.add_book(code, f"Book {code}", "", "", "Shelf 1", f"{code}-A")
students = []
for n, mail in enumerate(("ada@example.com", "bola@example.com"), start=1):
    _, _, info = db.register_user(f"s{n}", "pw", f"Student {n}", mail, f"0801234567{n}", "1 Road, Abuja", photo())
    db.set_user_status(head, info["user_id"], "approved")
    students.append(info["user_id"])
today = date.today()
loans.borrow_book(students[0], "BK001-A", today=today - timedelta(days=20))   # due 6 days ago
loans.borrow_book(students[1], "BK002-A", today=today - timedelta(days=3))    # not due yet
loans.borrow_book(students[1], "BK003-A", today=today - timedelta(days=30))   # due 16 days ago
db.get_connection().execute("UPDATE users SET email = NULL WHERE id = ?", (students[1],)).connection.commit()

overdue = db_helper.get_reminder_targets(overdue_only=True)
assert [t["copy_code"] for t in overdue] == ["BK003-A", "BK001-A"], "most overdue first"
first = next(t for t in overdue if t["copy_code"] == "BK001-A")
assert first["days_overdue"] == 6 and first["fine_so_far_ngn"] == 500.0, first      # (6 - 1 grace) x 100
assert next(t for t in overdue if t["copy_code"] == "BK003-A")["fine_so_far_ngn"] == 1500.0
assert len(db_helper.get_reminder_targets(overdue_only=False)) == 3

subject, body = email_helper.build_loan_reminder_message("Student 1", "Book BK001", "BK001-A", "2026-12-07", 6, 500)
assert "Overdue" in subject and "6 day(s) overdue" in body and "NGN 500.00" in body

# ---------- sending: refused until set up, then through a stand-in server ----------
assert not db_helper.email_configured()
assert email_helper.send_email("ada@example.com", "s", "b")[0] is False

sent_messages = []


class FakeServer:
    def __init__(self, host, port, timeout=None):
        assert (host, port) == ("smtp.example.com", 465)
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def login(self, user, password):
        assert (user, password) == ("library@example.com", "app-password-123")
    def send_message(self, message):
        sent_messages.append(message)


os.environ.update(SMTP_HOST="smtp.example.com", SMTP_PORT="465", SMTP_SENDER="library@example.com",
                  SMTP_APP_PASSWORD="app-password-123")
email_helper.smtplib.SMTP_SSL = FakeServer
assert db_helper.email_configured()
sent, problems = db_helper.send_reminders(head, overdue)
assert sent == 1 and len(problems) == 1 and "no email address" in problems[0], (sent, problems)
assert sent_messages[0]["To"] == "ada@example.com" and "BK001-A" in sent_messages[0]["Subject"]
assert "send_reminders" in [r["action"] for r in db.get_audit_log()]

shutil.rmtree(work)
print("All reminder and staff account checks passed")
