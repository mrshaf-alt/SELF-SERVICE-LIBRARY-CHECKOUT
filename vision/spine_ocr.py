"""Read title text from a book spine (or cover) photo with Tesseract.

Spine text runs sideways (either way up), so the photo is read in all four orientations;
the reading Tesseract is most confident about wins.

Tesseract is found in this order (never hard-coded):
    1. --tesseract C:\\path\\to\\tesseract.exe
    2. the TESSERACT_CMD environment variable
    3. tesseract on the PATH
    4. the usual Windows install folder, C:\\Program Files\\Tesseract-OCR\\tesseract.exe

Example (from the repo root):
    python vision/spine_ocr.py C:\\path\\to\\book_1.png
"""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

WINDOWS_DEFAULT = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")


def find_tesseract(explicit=None):
    """Return the Tesseract program to run, or None if it cannot be found.
    A path given on purpose (--tesseract) must exist; it is never silently replaced."""
    if explicit:
        return str(explicit) if Path(explicit).is_file() else None
    for candidate in (os.environ.get("TESSERACT_CMD"), shutil.which("tesseract")):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return str(WINDOWS_DEFAULT) if WINDOWS_DEFAULT.is_file() else None


def run_tesseract(tesseract, image, psm):
    """OCR one PIL image. Returns (text, score): score adds up Tesseract's confidence for each
    word containing letters, so a confident, longer reading beats an upside-down jumble."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "view.png"
        image.save(path)
        result = subprocess.run([tesseract, str(path), "stdout", "--psm", psm, "tsv"],
                                check=True, capture_output=True, text=True, encoding="utf-8")
    words, score = [], 0.0
    for line in result.stdout.splitlines()[1:]:
        columns = line.split("\t")
        if len(columns) < 12 or not columns[11].strip():
            continue
        word, confidence = columns[11].strip(), float(columns[10])
        words.append(word)
        if confidence > 0 and any(character.isalpha() for character in word):
            score += confidence * len(word)
    return " ".join(words), score


def read_spine(image_path, tesseract, psm="6"):
    """Read the photo in all four orientations; return the text Tesseract is most confident about."""
    image = ImageOps.exif_transpose(Image.open(image_path)).convert("L")   # greyscale reads better
    readings = [run_tesseract(tesseract, image.rotate(angle, expand=True), psm) for angle in (0, 90, 180, 270)]
    return max(readings, key=lambda reading: reading[1])[0]


def main():
    parser = argparse.ArgumentParser(description="Read text from a book spine photo.")
    parser.add_argument("image", type=Path, help="Path to the cropped photo")
    parser.add_argument("--psm", choices=("6", "11"), default="6",
                        help="Tesseract layout mode: 6 = one block of text, 11 = scattered text")
    parser.add_argument("--tesseract", help="Full path to tesseract.exe, if it is not found by itself")
    args = parser.parse_args()

    if not args.image.is_file():
        parser.error(f"Image not found: {args.image}")
    tesseract = find_tesseract(args.tesseract)
    if tesseract is None:
        parser.error("Tesseract not found. Install it, or pass --tesseract C:\\path\\to\\tesseract.exe "
                     "or set the TESSERACT_CMD environment variable.")

    print(read_spine(args.image, tesseract, args.psm) or "No text detected.")


if __name__ == "__main__":
    main()
