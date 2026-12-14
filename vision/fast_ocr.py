"""Fast OCR for book crops on an ordinary laptop (no graphics card).

Reading every crop in all four directions is what made checkout slow (4 full EasyOCR passes per
book). This reads the most likely direction first and stops as soon as a reading is clear:

    tall, narrow crop  -> a standing spine: try sideways first (90, then 270), then 0, then 180
    wide or square     -> a cover: try upright first (0), then 90, 270, 180
    stop early         -> when a reading has enough letters with good EasyOCR confidence
    shrink             -> crops larger than MAX_SIDE pixels are scaled down first
    time limit         -> no new direction is started after TIME_BUDGET seconds for one book

Usually one or two passes are enough, so a book takes a few seconds instead of four full passes.
"""
import time

import numpy as np
from PIL import Image

MAX_SIDE = 960          # longest side fed to OCR, in pixels (book text stays readable at this size)
MIN_LETTERS = 8         # a "clear" reading has at least this many letters...
MIN_CONFIDENCE = 0.45   # ...at this average EasyOCR confidence
TIME_BUDGET = 8.0       # seconds per book before no further directions are tried
SPINE_RATIO = 1.3       # height / width above this means a standing spine


def directions(image):
    """PIL rotation angles to try, most likely first (PIL rotates anticlockwise)."""
    width, height = image.size
    if height > SPINE_RATIO * width:
        return (90, 270, 0, 180)
    return (0, 90, 270, 180)


def shrink(image, max_side=MAX_SIDE):
    width, height = image.size
    scale = max_side / max(width, height)
    if scale >= 1:
        return image
    return image.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.BILINEAR)


def reading_quality(results):
    """results: EasyOCR readtext(detail=1) output [(box, text, confidence), ...].
    Returns (text, letters, average confidence weighted by letters)."""
    text = " ".join(r[1] for r in results).strip()
    letters = sum(ch.isalpha() for ch in text)
    if not letters:
        return text, 0, 0.0
    weighted = sum(r[2] * sum(ch.isalpha() for ch in r[1]) for r in results) / letters
    return text, letters, weighted


def read_book(reader, image, budget=TIME_BUDGET, clock=time.monotonic):
    """Read one book crop with an easyocr.Reader. Returns the texts found, best reading first.

    `reader` only needs a readtext(array, detail=1) method, so tests can pass a stand-in."""
    image = shrink(image.convert("RGB"))
    start = clock()
    readings = []                                   # (letters x confidence, text)
    for angle in directions(image):
        if readings and clock() - start > budget:
            break
        view = image if angle == 0 else image.rotate(angle, expand=True)
        text, letters, confidence = reading_quality(reader.readtext(np.asarray(view), detail=1))
        if text:
            readings.append((letters * confidence, text))
        if letters >= MIN_LETTERS and confidence >= MIN_CONFIDENCE:
            break                                   # clear reading: no need for other directions
    readings.sort(key=lambda item: item[0], reverse=True)
    return [text for _, text in readings]
