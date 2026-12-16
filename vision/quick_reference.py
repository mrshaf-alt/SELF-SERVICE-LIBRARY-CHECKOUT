"""Quickest way to set up the image matcher: photograph the books in catalogue order, then let this
script name the photos with their copy codes and build the index.

Run from the repo root (with the virtual environment active):

    python vision/quick_reference.py list
        Shows the books in order (copy code, title, shelf). Photograph them in exactly this order.

    python vision/quick_reference.py name "C:\\path\\to\\photos"
        Names the photos BK001-A_1.jpg, BK002-A_1.jpg ... in catalogue order (copies, never renames
        your originals) into vision/reference_photos, after showing you the plan.
        --per-book 2   if you took 2 photos of every book (e.g. front and spine)
        --by-time      order the photos by the time they were taken instead of by file name
        --start BK011-A  if this batch starts part-way through the list

    python vision/quick_reference.py build
        Builds the image matcher index from vision/reference_photos (same as matcher.py build).
"""
import argparse
import csv
import re
import shutil
import sys
from pathlib import Path

VISION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VISION_DIR.parent
CATALOGUE = REPO_ROOT / "data" / "catalogue.csv"
OUT_DIR = VISION_DIR / "reference_photos"
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".heic"}


def copies():
    with open(CATALOGUE, newline="", encoding="utf-8") as f:
        return [row for row in csv.DictReader(f) if (row.get("copy_code") or "").strip()]


def natural(path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def photos(folder, by_time):
    files = [p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in IMAGE_TYPES]
    return sorted(files, key=(lambda p: p.stat().st_mtime) if by_time else natural)


def cmd_list(_args):
    for n, row in enumerate(copies(), start=1):
        print(f"{n:>2}. {row['copy_code']:<9} {row['title'][:60]:<60} {row.get('shelf', '')}")


def cmd_name(args):
    books = copies()
    if args.start:
        codes = [b["copy_code"] for b in books]
        if args.start.upper() not in codes:
            sys.exit(f"{args.start} is not a copy code in the catalogue.")
        books = books[codes.index(args.start.upper()):]
    files = photos(args.folder, args.by_time)
    if not files:
        sys.exit(f"No photos (.jpg, .png, .heic, .webp) found in {args.folder}")
    per = args.per_book
    needed = len(books) * per
    if len(files) % per:
        sys.exit(f"Found {len(files)} photos, which is not a multiple of --per-book {per}. "
                 "Delete any extra or blurry shots and try again.")
    if len(files) > needed:
        sys.exit(f"Found {len(files)} photos but only {len(books)} books left in the list "
                 f"({needed} photos expected). Delete the extra photos and try again.")
    plan = []
    for i, path in enumerate(files):
        book = books[i // per]
        plan.append((path, f"{book['copy_code']}_{i % per + 1}{path.suffix.lower()}", book["title"]))
    print(f"{len(files)} photos -> {len(files) // per} books ({per} per book):\n")
    for path, new, title in plan:
        print(f"  {path.name:<28} -> {new:<16} {title[:50]}")
    if len(files) < needed:
        print(f"\nNote: only the first {len(files) // per} books are covered; the rest have no photo yet.")
    if not args.yes and input("\nIs every photo next to the right title? Type y to continue: ").strip().lower() != "y":
        sys.exit("Nothing copied.")
    OUT_DIR.mkdir(exist_ok=True)
    for path, new, _ in plan:
        shutil.copy2(path, OUT_DIR / new)
    print(f"\nCopied {len(plan)} photos to {OUT_DIR}. Next: python vision/quick_reference.py build")


def cmd_build(_args):
    import subprocess
    if not OUT_DIR.is_dir() or not any(OUT_DIR.iterdir()):
        sys.exit(f"No photos in {OUT_DIR} yet. Run the 'name' step first.")
    sys.exit(subprocess.call([sys.executable, str(VISION_DIR / "matcher.py"), "build", str(OUT_DIR)]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(func=cmd_list)
    n = sub.add_parser("name")
    n.add_argument("folder")
    n.add_argument("--per-book", type=int, default=1)
    n.add_argument("--by-time", action="store_true")
    n.add_argument("--start")
    n.add_argument("--yes", action="store_true", help="skip the confirmation question")
    n.set_defaults(func=cmd_name)
    sub.add_parser("build").set_defaults(func=cmd_build)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
