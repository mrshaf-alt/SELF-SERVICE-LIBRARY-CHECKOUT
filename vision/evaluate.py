"""Evaluate book detection and matching on test photos, for the report. Nothing is borrowed:
the database is only read.

1. Make an answer sheet for your test photos (photos the detector was NOT trained on):
       python vision/evaluate.py template C:/path/to/test-photos
   Open answers.csv and type the copy codes in each photo, separated by spaces, e.g.  BK004-A BK010-A
   (order does not matter). Leave a row blank to skip that photo.

2. Score the system:
       python vision/evaluate.py run C:/path/to/test-photos --answers answers.csv
       python vision/evaluate.py run C:/path/to/test-photos --answers answers.csv --matcher ocr
       python vision/evaluate.py run C:/path/to/single-books --answers answers.csv --one-book-per-photo

   Results go to vision/evaluation/<date-time>/ :
       summary.md      the results table for the report
       summary.json    the same numbers for any later charts
       books.csv       every book found: guesses, confidence, right or wrong, decision
       failures.csv    every miss, wrong guess and wrong lend, to discuss in the report
       crops/          the cropped books, named by photo and position, for figures

Measures
    Detection   photos where the number of boxes equals the number of books; books found
    Matching    top-1 accuracy (first guess right) and top-3 accuracy (right book among 3 guesses),
                out of all books in the answer sheet, so missed books count as wrong
    Decisions   at the library's match threshold: books lent automatically, sent to staff,
                and WRONG LENDS (lent automatically as the wrong book), the error that matters most
"""
import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

VISION_DIR = Path(__file__).resolve().parent
if str(VISION_DIR) not in sys.path:
    sys.path.insert(0, str(VISION_DIR))

import checkout_bridge as bridge  # noqa: E402  (puts backend/ on the path)
from checkout_bridge import db  # noqa: E402

IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
CODE = re.compile(r"BK\d+-[A-Z]+", re.IGNORECASE)


def photos_in(folder):
    return sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in IMAGE_TYPES)


def write_template(folder, out):
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["photo", "copy_codes", "notes"])
        for photo in photos_in(folder):
            writer.writerow([photo.name, "", ""])


def read_answers(path):
    """{photo name: [copy codes]} for rows with at least one copy code."""
    answers = {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            codes = [c.upper() for c in CODE.findall(row.get("copy_codes", ""))]
            if row.get("photo") and codes:
                answers[row["photo"].strip()] = codes
    return answers


def all_catalogue():
    """Every copy in the catalogue, whatever its loan status (evaluation is not about the shelf)."""
    return [{"copy_code": row["copy_code"], "edition": row["edition"] or "",
             "isbn": re.sub(r"[^0-9X]", "", (row["isbn"] or "").upper()),
             "text": " ".join(str(row[c] or "") for c in ("title", "author", "edition")).strip()}
            for row in db.get_books()]


def score_photo(truth, predictions, threshold):
    """truth: list of copy codes; predictions: list of match dicts (or None), one per crop.
    Each true book can be claimed once; the most confident guesses claim first."""
    order = sorted(range(len(predictions)),
                   key=lambda i: -(predictions[i] or {}).get("confidence", 0))
    left_top1, left_top3 = Counter(truth), Counter(truth)
    rows = [None] * len(predictions)
    for i in order:
        match = predictions[i]
        top1 = match["copy_code"] if match else None
        guesses = [code for code, _ in match["top3"]] if match else []
        right1 = bool(top1 and left_top1[top1] > 0)
        if right1:
            left_top1[top1] -= 1
        hit3 = next((code for code in guesses if left_top3[code] > 0), None)
        if hit3:
            left_top3[hit3] -= 1
        confidence = match["confidence"] if match else 0.0
        decision = "lend" if match and confidence >= threshold else ("staff" if match else "unreadable")
        rows[i] = {"top1": top1 or "", "confidence": round(confidence, 3),
                   "top3": " ".join(f"{c}:{s:.2f}" for c, s in (match["top3"] if match else [])),
                   "top1_right": right1, "top3_right": bool(hit3), "decision": decision,
                   "wrong_lend": decision == "lend" and not right1}
    return rows


def evaluate(items, detector, matcher, threshold, crop_dir=None):
    """items: [(photo path, true copy codes)]. Returns (summary dict, book rows, failure rows)."""
    from PIL import Image
    book_rows, failures = [], []
    totals = Counter()
    for photo, truth in items:
        image = Image.open(photo).convert("RGB")
        crops = detector.detect(image) if detector else [image]
        predictions = []
        for n, crop in enumerate(crops, start=1):
            path = (crop_dir / f"{photo.stem}_book{n}.png") if crop_dir else None
            if path:
                crop.save(path)
            else:
                path = Path(photo.parent, f".eval_{photo.stem}_{n}.png")
                crop.save(path)
            try:
                predictions.append(matcher(path))
            finally:
                if not crop_dir:
                    path.unlink(missing_ok=True)
        rows = score_photo(truth, predictions, threshold)
        totals["photos"] += 1
        totals["books"] += len(truth)
        totals["boxes"] += len(crops)
        totals["books_found"] += min(len(crops), len(truth))
        totals["count_right"] += len(crops) == len(truth)
        for n, row in enumerate(rows, start=1):
            totals["top1"] += row["top1_right"]
            totals["top3"] += row["top3_right"]
            totals[row["decision"]] += 1
            totals["wrong_lend"] += row["wrong_lend"]
            totals["right_lend"] += row["decision"] == "lend" and row["top1_right"]
            book_rows.append({"photo": photo.name, "book": n, "truth": " ".join(truth), **row})
            if row["wrong_lend"]:
                failures.append({"photo": photo.name, "book": n, "problem": "WRONG LEND",
                                 "details": f"lent as {row['top1']} ({row['confidence']:.0%}); truth {' '.join(truth)}"})
            elif not row["top1_right"]:
                failures.append({"photo": photo.name, "book": n, "problem": "wrong first guess",
                                 "details": f"guessed {row['top1'] or 'nothing'}; top 3 {row['top3'] or '-'}"})
        if len(crops) != len(truth):
            kind = "missed book(s)" if len(crops) < len(truth) else "extra or split box(es)"
            failures.append({"photo": photo.name, "book": "-", "problem": kind,
                             "details": f"{len(truth)} books, {len(crops)} boxes"})

    books = totals["books"] or 1
    summary = {
        "photos": totals["photos"], "books": totals["books"], "boxes": totals["boxes"],
        "photos_with_right_count": totals["count_right"],
        "books_found_pct": round(100 * totals["books_found"] / books, 1),
        "top1_accuracy_pct": round(100 * totals["top1"] / books, 1),
        "top3_accuracy_pct": round(100 * totals["top3"] / books, 1),
        "lent_automatically": totals["lend"], "lent_correctly": totals["right_lend"],
        "wrong_lends": totals["wrong_lend"], "sent_to_staff": totals["staff"], "unreadable": totals["unreadable"],
        "threshold": threshold,
    }
    return summary, book_rows, failures


def summary_markdown(s, setup):
    pct = lambda n: f"{100 * n / s['books']:.1f}%" if s["books"] else "-"
    lines = [
        "# Evaluation results", "",
        f"Run: {setup['when']} | detector: {setup['detector']} | matcher: {setup['matcher']} | "
        f"threshold: {s['threshold']:.2f}", "",
        "| Measure | Result |", "|---|---|",
        f"| Test photos | {s['photos']} |",
        f"| Books in the photos | {s['books']} |",
        f"| Photos with the right number of boxes | {s['photos_with_right_count']} of {s['photos']} |",
        f"| Books found by the detector | {s['books_found_pct']}% |",
        f"| Top-1 accuracy (first guess right) | {s['top1_accuracy_pct']}% |",
        f"| Top-3 accuracy (right book among 3 guesses) | {s['top3_accuracy_pct']}% |",
        f"| Lent automatically | {s['lent_automatically']} ({pct(s['lent_automatically'])}) |",
        f"| ...of which the wrong book (wrong lends) | {s['wrong_lends']} |",
        f"| Sent to staff to confirm | {s['sent_to_staff']} ({pct(s['sent_to_staff'])}) |",
        f"| No readable match | {s['unreadable']} |",
        "",
        "Percentages are out of all books in the answer sheet, so books the detector missed count as wrong.",
    ]
    return "\n".join(lines) + "\n"


def save_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main(argv=None, detector=None, matcher=None):
    parser = argparse.ArgumentParser(description="Evaluate detection and matching on test photos.")
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template", help="Make an answer sheet for a folder of test photos")
    template.add_argument("folder", type=Path)
    template.add_argument("--out", type=Path, default=Path("answers.csv"))
    run = sub.add_parser("run", help="Score detection and matching")
    run.add_argument("folder", type=Path)
    run.add_argument("--answers", type=Path, required=True)
    run.add_argument("--matcher", choices=("image", "ocr"), default="image")
    run.add_argument("--one-book-per-photo", action="store_true", help="Skip the detector: each photo is one book")
    run.add_argument("--out", type=Path, default=VISION_DIR / "evaluation")
    args = parser.parse_args(argv)

    if not args.folder.is_dir():
        parser.error(f"Folder not found: {args.folder}")
    if args.command == "template":
        if args.out.exists():
            parser.error(f"{args.out} already exists: choose another --out so typed answers are not lost.")
        write_template(args.folder, args.out)
        print(f"Answer sheet with {len(photos_in(args.folder))} photos written to {args.out}. "
              "Type the copy codes in each photo, then use the run command.")
        return 0

    db.initialize_database()
    answers = read_answers(args.answers)
    items = [(p, answers[p.name]) for p in photos_in(args.folder) if p.name in answers]
    if not items:
        parser.error("No photo in the folder has copy codes in the answer sheet.")
    unknown = sorted({c for _, codes in items for c in codes} - {e["copy_code"] for e in all_catalogue()})
    if unknown:
        print(f"Warning: not in the catalogue, so they can never be matched: {', '.join(unknown)}")

    setup = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "detector": "none (one book per photo)",
             "matcher": args.matcher}
    if not args.one_book_per_photo and detector is None:
        import kiosk_pipeline
        detector, note = kiosk_pipeline.load_detector()
        if detector is None:
            parser.error(f"{note} Put the weights in weights/ or use --one-book-per-photo.")
        setup["detector"] = detector.weights.name
    elif detector is not None:
        setup["detector"] = getattr(detector, "name", "custom")
    if matcher is None:
        if args.matcher == "image":
            from image_matcher import ClipEmbedder, ImageMatcher
            matcher = ImageMatcher(ClipEmbedder())
        else:
            matcher = bridge.OcrMatcher(all_catalogue())

    folder = args.out / datetime.now().strftime("%Y%m%d-%H%M%S")
    (folder / "crops").mkdir(parents=True, exist_ok=True)
    threshold = db.get_setting("match_threshold")
    summary, book_rows, failures = evaluate(items, detector, matcher, threshold, folder / "crops")

    (folder / "summary.md").write_text(summary_markdown(summary, setup), encoding="utf-8")
    (folder / "summary.json").write_text(json.dumps({**summary, **setup}, indent=2), encoding="utf-8")
    save_csv(folder / "books.csv", book_rows, ["photo", "book", "truth", "top1", "confidence", "top3",
                                               "top1_right", "top3_right", "decision", "wrong_lend"])
    save_csv(folder / "failures.csv", failures, ["photo", "book", "problem", "details"])
    print(summary_markdown(summary, setup))
    print(f"Saved to {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
