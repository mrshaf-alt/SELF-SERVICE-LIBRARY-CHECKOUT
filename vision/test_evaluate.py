"""Checks for evaluate.py. Run from the repo root: python vision/test_evaluate.py
Uses a temporary database and stand-ins for the detector and matcher with known answers."""
import csv
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image

work = Path(tempfile.mkdtemp())
os.environ["LIBRARY_DB"] = str(work / "test.db")       # must be set before the backend is imported
sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402
from evaluate import db  # noqa: E402

db.initialize_database()
for n in range(1, 7):
    db.add_book(f"BK00{n}", f"Book {n}", "", "", "Shelf 1", f"BK00{n}-A")
threshold = db.get_setting("match_threshold")

photos = work / "photos"
photos.mkdir()
for name in ("stack1.jpg", "stack2.jpg", "stack3.jpg", "skip.jpg"):
    Image.new("RGB", (300, 400), (180, 170, 150)).save(photos / name)

# 1. answer sheet
sheet = work / "answers.csv"
ev.main(["template", str(photos), "--out", str(sheet)])
rows = list(csv.DictReader(open(sheet, encoding="utf-8")))
assert [r["photo"] for r in rows] == ["skip.jpg", "stack1.jpg", "stack2.jpg", "stack3.jpg"]
try:
    ev.main(["template", str(photos), "--out", str(sheet)])
    raise AssertionError("an existing answer sheet must never be overwritten")
except SystemExit:
    pass
answers = {"stack1.jpg": "BK001-A BK002-A", "stack2.jpg": "bk003-a; BK004-A", "stack3.jpg": "BK005-A BK006-A"}
with open(sheet, "w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["photo", "copy_codes", "notes"])
    writer.writerows([["skip.jpg", "", "blank rows are skipped"]] + [[k, v, ""] for k, v in answers.items()])
assert ev.read_answers(sheet)["stack2.jpg"] == ["BK003-A", "BK004-A"], "codes are read in any style"

# 2. stand-ins: the detector finds 2 books in stacks 1-2 but only 1 in stack 3
class Detector:
    name = "stand-in"
    def detect(self, image):
        self.count = getattr(self, "count", 0) + 1
        w, h = image.size
        halves = [image.crop((0, 0, w, h // 2)), image.crop((0, h // 2, w, h))]
        return halves if self.count < 3 else halves[:1]

def m(code, conf, *others):
    return {"copy_code": code, "confidence": conf, "top3": [[code, conf]] + [[o, 0.1] for o in others]}

script = iter([
    m("BK001-A", 0.95), m("BK002-A", 0.60),            # stack 1: right & lent; right but unsure -> staff
    m("BK005-A", 0.90, "BK003-A"), None,               # stack 2: WRONG LEND (right one 2nd guess); unreadable
    m("BK006-A", 0.97),                                # stack 3: right & lent; BK005-A missed by the detector
])
ev.main(["run", str(photos), "--answers", str(sheet), "--out", str(work / "out")],
        detector=Detector(), matcher=lambda path: next(script))

folder = next((work / "out").iterdir())
summary = json.loads((folder / "summary.json").read_text())
assert summary["photos"] == 3 and summary["books"] == 6 and summary["boxes"] == 5
assert summary["photos_with_right_count"] == 2 and summary["books_found_pct"] == 83.3
assert summary["top1_accuracy_pct"] == 50.0, summary          # BK001, BK002, BK006 of 6
assert summary["top3_accuracy_pct"] == 66.7, summary          # + BK003 as 2nd guess
assert summary["lent_automatically"] == 3 and summary["lent_correctly"] == 2 and summary["wrong_lends"] == 1
assert summary["sent_to_staff"] == 1 and summary["unreadable"] == 1
failures = list(csv.DictReader(open(folder / "failures.csv", encoding="utf-8")))
problems = [f["problem"] for f in failures]
assert problems.count("WRONG LEND") == 1 and "missed book(s)" in problems
assert len(list((folder / "crops").iterdir())) == 5, "every crop is saved for the report"
table = (folder / "summary.md").read_text()
assert "| Top-1 accuracy (first guess right) | 50.0% |" in table and "wrong lends) | 1 |" in table

# a book claimed once cannot be counted twice
rows = ev.score_photo(["BK001-A"], [m("BK001-A", 0.9), m("BK001-A", 0.8)], threshold)
assert [r["top1_right"] for r in rows] == [True, False] and rows[1]["wrong_lend"]

shutil.rmtree(work)
print("All evaluation checks passed")
