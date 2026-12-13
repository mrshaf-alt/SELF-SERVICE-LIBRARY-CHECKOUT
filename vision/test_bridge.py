"""Automatic checks for checkout_bridge.py. Run from the repo root: python vision/test_bridge.py
Uses a temporary database and folders, and stand-in matches, so EasyOCR is not needed."""
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image

work = Path(tempfile.mkdtemp())
os.environ["LIBRARY_DB"] = str(work / "test.db")       # must be set before importing the backend
os.environ["LIBRARY_PHOTOS"] = str(work / "photos")
os.environ["LIBRARY_CROPS"] = str(work / "crops")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import checkout_bridge as bridge  # noqa: E402
from checkout_bridge import db, loans  # noqa: E402


def image_bytes(fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", (300, 360), (150, 120, 90)).save(buffer, fmt)
    return buffer.getvalue()


db.initialize_database()
db.add_staff("staff1", "pw")
db.add_book("BK027", "Gwaidayara", "Bukar Usman", "", "Shelf 4", "BK027-A")
db.add_book("BK028", "Dan Agwai Da Kura", "Bukar Usman", "", "Shelf 4", "BK028-A")
db.add_book("BK010", "Childhood and Child Labour", "Jane Humphries", "", "Shelf 2", "BK010-A")
_, _, user = db.register_user("ada", "pw", "Ada Test", "ada@example.com", "08012345678",
                              "12 Library Road, Abuja", image_bytes())
db.set_user_status(1, user["user_id"], "approved")

# ranking: clear OCR text picks the right book with high confidence
catalogue = bridge.load_catalogue()
match = bridge.rank_catalogue("CHILDHOOD AND CHILD LABOUR Jane Humphries", catalogue)
assert match["copy_code"] == "BK010-A" and match["confidence"] >= 0.9, match
assert len(match["top3"]) == 3
assert bridge.rank_catalogue("", catalogue) is None, "no text, no guess"

# the two Bukar Usman books look alike: author-only text must not be confident
unsure = bridge.rank_catalogue("Bukar Usman", catalogue)
assert unsure["confidence"] < db.get_setting("match_threshold"), unsure

# borrower lookup
assert bridge.find_borrower(user=user["user_code"].lower())["id"] == user["user_id"]
assert bridge.find_borrower(qr=user["qr_token"])["id"] == user["user_id"]
for bad in ({"user": "nobody"}, {"qr": "fake"}):
    try:
        bridge.find_borrower(**bad)
        raise AssertionError("unknown borrower must stop the bridge")
    except SystemExit:
        pass

# dry run logs nothing
crop = work / "book_1.png"
crop.write_bytes(image_bytes())
results = bridge.process(user["user_id"], [("book_1.png", unsure, crop)], dry_run=True)
assert results[0]["status"] == "dry_run: would flag for staff"
assert loans.get_all_loans() == [] and loans.get_flagged_checkouts() == []

# real run: confident match becomes a loan; uncertain one is flagged with its photo kept
results = bridge.process(user["user_id"], [("cover.png", match, crop), ("spine.png", unsure, crop),
                                           ("blurry.png", None, crop)])
assert [r["status"] for r in results] == ["borrowed", "flagged", "no_text"], results
assert loans.get_all_loans()[0]["copy_code"] == "BK010-A"
flag = loans.get_flagged_checkouts()[0]
assert (db.CROP_DIR / flag["image_path"]).exists(), "crop kept for staff review"

# staff confirm the flagged book -> loan logged
ok, _ = loans.confirm_flagged_checkout(1, flag["id"], "BK028-A")
assert ok and loans.get_all_loans()[0]["copy_code"] == "BK028-A"

# --matches mode with a JSON file in the agreed format (one item, image path missing is fine)
matches_file = work / "matches.json"
matches_file.write_text(json.dumps([{"copy_code": "BK027-A", "confidence": 0.95,
                                      "top3": [["BK027-A", 0.95], ["BK028-A", 0.03]]}]))
bridge.main(["--user", "ada", "--matches", str(matches_file)])
assert loans.get_all_loans()[0]["copy_code"] == "BK027-A"

# two editions of one title: the edition printed on the cover decides; without it, staff decide
db.add_book("BK040", "Public Relations Strategy", "Sandra Oliver", "", "Shelf 1", "BK040-A", edition="Second Edition")
db.add_book("BK041", "Public Relations Strategy", "Sandra Oliver", "", "Shelf 1", "BK041-A", edition="Third Edition")
catalogue = bridge.load_catalogue()
third = bridge.rank_catalogue("PUBLIC RELATIONS STRATEGY Third Edition Sandra Oliver", catalogue)
assert third["copy_code"] == "BK041-A" and third["confidence"] >= db.get_setting("match_threshold"), third
second = bridge.rank_catalogue("Public Relations Strategy SECOND EDITION Sandra Oliver", catalogue)
assert second["copy_code"] == "BK040-A" and second["confidence"] >= db.get_setting("match_threshold"), second
no_edition = bridge.rank_catalogue("Public Relations Strategy Sandra Oliver", catalogue)
assert no_edition["confidence"] < db.get_setting("match_threshold"), no_edition
short_style = bridge.rank_catalogue("Public Relations Strategy 3rd ed. Sandra Oliver", catalogue)
assert short_style["copy_code"] == "BK041-A" and short_style["confidence"] >= db.get_setting("match_threshold")
assert bridge.edition_numbers("Third Edition") == bridge.edition_numbers("3rd Edition") == {3}
assert bridge.edition_numbers("1-7th Edition") == {7} and bridge.edition_numbers("Gwaidayara") == set()
assert bridge.edition_numbers("The third man") == set(), "an ordinal without 'edition' is not an edition"

# an ISBN read off the back cover is an exact match; one shared by two copies on the shelf is not enough
db.add_book("BK050", "Exploring Creativity", "Brian Moeran", "9781107033436", "Shelf 2", "BK050-A")
isbn_read = bridge.rank_catalogue("ISBN 978-1-107-03343-6 Cambridge", bridge.load_catalogue())
assert isbn_read["copy_code"] == "BK050-A" and isbn_read["confidence"] == 1.0, isbn_read
connection = db.get_connection()
connection.execute("INSERT INTO copies (book_id, copy_code) SELECT id, 'BK050-B' FROM books WHERE book_id = 'BK050'")
connection.commit()
connection.close()
two_copies = bridge.rank_catalogue("ISBN 9781107033436", bridge.load_catalogue())
assert two_copies["confidence"] < 1.0, two_copies

shutil.rmtree(work)
print("All bridge checks passed")
