import argparse
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Read text from a book spine photo.")
    parser.add_argument("image", type=Path, help="Path to the cropped photo")
    parser.add_argument("--psm", choices=("6", "11"), default="6")
    args = parser.parse_args()

    if not args.image.is_file():
        parser.error(f"Image not found: {args.image}")

    tesseract = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if not tesseract.is_file():
        parser.error(f"Tesseract not found at {tesseract}")

    result = subprocess.run(
        [str(tesseract), str(args.image), "stdout", "--psm", args.psm],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    print(result.stdout.strip() or "No text detected.")


if __name__ == "__main__":
    main()