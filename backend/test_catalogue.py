"""Checks for load_catalogue.py. Run from the repo root: python backend/test_catalogue.py"""
import io
import os
import tempfile
from pathlib import Path

from PIL import Image

work = Path(tempfile.mkdtemp())
os.environ["LIBRARY_DB"] = str(work / "test.db")       # must be set before importing database
os.environ["LIBRARY_PHOTOS"] = str(work / "photos")    # test photos never touch backend/photos
import database as db  # noqa: E402
import load_catalogue as lc  # noqa: E402
import loan_logic as loans  # noqa: E402


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (200, 200), (150, 120, 90)).save(buffer, "PNG")
    return buffer.getvalue()


def write(name, text):
    path = work / name
    path.write_text(text, encoding="utf-8")
    return path


db.initialize_database()

# the real catalogue in the repo loads cleanly
rows, errors, warnings = lc.read_catalogue(lc.DEFAULT_CSV)
assert not errors and len(rows) == 30, errors
assert all(r["title"] == r["title"].strip() for r in rows), "spaces are tidied"

# check digits
assert lc.isbn_problem("9780749420666") is None
assert lc.isbn_problem("9780749420669") is not None, "ISBN-10 check digit kept on an ISBN-13"
assert lc.isbn_problem("0749420669") is None and lc.isbn_problem("") is None

# bad files are refused with clear errors, and nothing is loaded
bad = write("bad.csv", "book_id,copy_code,title,status\nBK1,BK1-A,One,Available\nBK2,BK9-A,,Maybe\nBK1,BK1-A,One,\n")
_, errors, _ = lc.read_catalogue(bad)
assert any("title is empty" in e for e in errors)
assert any("should start with its book_id" in e for e in errors)
assert any("Available, On loan or Lost" in e for e in errors)
assert any("appears twice" in e for e in errors)
assert lc.main([str(bad)]) == 1 and db.get_books() == []

# load, then load again: nothing is duplicated
first = lc.load(rows)
assert first["books_added"] == 30 and first["copies_added"] == 30
again = lc.load(rows)
assert again["books_added"] == 0 and again["copies_added"] == 0 and again["books_updated"] == 0
assert len(db.get_books()) == 30

# an edited title updates; a second copy is added; a copy on loan keeps its status
_, _, user = db.register_user("ada", "pw", "Ada Test", "ada@example.com", "08012345678",
                              "12 Library Road, Abuja", photo())
db.add_staff("staff1", "pw")
db.set_user_status(1, user["user_id"], "approved")
loans.borrow_book(user["user_id"], "BK001-A")
edited = [dict(r) for r in rows]
edited[0]["title"] = "Restructuring for Corporate Success"
edited.append({**edited[0], "copy_code": "BK001-B"})
summary = lc.load(edited)
assert summary["books_updated"] == 1 and summary["copies_added"] == 1
copies = {row["copy_code"]: row["copy_status"] for row in db.get_books()}
assert copies["BK001-A"] == "on_loan" and copies["BK001-B"] == "available"

# --remove-missing drops unused copies but keeps any with loan history
summary = lc.load([r for r in edited if r["copy_code"] not in ("BK001-A", "BK030-A")], remove_missing=True)
assert summary["removed"] == ["BK030-A"] and summary["kept"] == ["BK001-A"]

# editions: stored, shown, updated, and checked across copies
books = {row["copy_code"]: row for row in db.get_books()}
assert books["BK004-A"]["edition"] == "Third Edition" and books["BK003-A"]["edition"] is None
edited = [dict(r) for r in rows]
edited[3]["edition"] = "Fourth Edition"
assert lc.load(edited)["books_updated"] >= 1
assert {r["copy_code"]: r for r in db.get_books()}["BK004-A"]["edition"] == "Fourth Edition"
mixed = write("mixed.csv", "book_id,copy_code,title,edition\nBK1,BK1-A,One,First Edition\nBK1,BK1-B,One,Second Edition\n")
assert any("edition differs" in e for e in lc.read_catalogue(mixed)[1])
no_column = write("old.csv", "book_id,copy_code,title\nBK9,BK9-A,Old Sheet\n")
assert not lc.read_catalogue(no_column)[1], "a sheet without the edition column still loads"

__import__("shutil").rmtree(work)
print("All catalogue checks passed")
