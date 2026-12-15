"""Checks for fast_ocr.py. Run from the repo root: python vision/test_fast_ocr.py
A stand-in OCR engine records which directions are read, so no EasyOCR download is needed."""
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fast_ocr  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 0.0
    def __call__(self):
        return self.now


class FakeReader:
    """Answers per direction (recognised by the image shape), and each read costs `cost` seconds."""
    def __init__(self, answers, clock, cost=3.0):
        self.answers, self.clock, self.cost, self.read = answers, clock, cost, []
    def readtext(self, array, detail=1):
        height, width = array.shape[:2]
        self.clock.now += self.cost
        key = "tall" if height > width else "wide"
        self.read.append(key)
        return self.answers.get((key, len(self.read)), [])


clear = [([], "PUBLIC RELATIONS STRATEGY", 0.91), ([], "Sandra Oliver", 0.88)]
garbled = [([], "~#l1", 0.20)]

# a standing spine (tall crop): read sideways first; a clear reading stops after ONE pass
clock = FakeClock()
spine = Image.new("RGB", (120, 600))
reader = FakeReader({("wide", 1): clear}, clock)
texts = fast_ocr.read_book(reader, spine, clock=clock)
assert texts[0].startswith("PUBLIC RELATIONS") and len(reader.read) == 1, reader.read
assert reader.read == ["wide"], "the tall spine was turned sideways before reading"

# a cover (wide crop): upright first; garbled -> next direction; clear -> stop (2 passes, not 4)
clock = FakeClock()
cover = Image.new("RGB", (500, 400))
reader = FakeReader({("wide", 1): garbled, ("tall", 2): clear}, clock)
texts = fast_ocr.read_book(reader, cover, clock=clock)
assert len(reader.read) == 2 and texts[0].startswith("PUBLIC"), (reader.read, texts)

# nothing clear: all four directions, unless the time limit is reached first
clock = FakeClock()
reader = FakeReader({("wide", 1): garbled}, clock, cost=1.0)
fast_ocr.read_book(reader, cover, clock=clock)
assert len(reader.read) == 4
clock = FakeClock()
reader = FakeReader({("wide", 1): garbled, ("tall", 2): garbled, ("tall", 3): garbled}, clock, cost=5.0)
fast_ocr.read_book(reader, cover, budget=8.0, clock=clock)
assert len(reader.read) == 2, f"stopped at the time limit after {len(reader.read)} passes"

# big photos are shrunk before reading; small ones are left alone
assert max(fast_ocr.shrink(Image.new("RGB", (4000, 3000))).size) == fast_ocr.MAX_SIDE
assert fast_ocr.shrink(Image.new("RGB", (300, 200))).size == (300, 200)
assert fast_ocr.reading_quality([]) == ("", 0, 0.0)

print("All fast OCR checks passed")
