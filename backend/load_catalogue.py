"""Load the library catalogue (data/catalogue.csv) into the database.

Columns: book_id, copy_code, title, author, edition, isbn, shelf, status
    - edition is optional (blank if the book has none), e.g. Third Edition
    - one row per physical copy; a second copy of a book repeats its book_id with a new
      copy_code (BK001-A, BK001-B, ...)
    - status: Available, On loan or Lost (blank means Available)

Safe to run again after editing the CSV: existing books are updated, new ones added.
A copy that is out on loan keeps that status whatever the CSV says.

Run from the repo root:
    python backend/load_catalogue.py                      # load data/catalogue.csv
    python backend/load_catalogue.py --dry-run            # only check the file
    python backend/load_catalogue.py --remove-missing     # also remove books not in the CSV
                                                          # (books with loan history are kept)
"""
import argparse
import csv
import re
import sys
from pathlib import Path

import database as db

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CSV = REPO_ROOT / "data" / "catalogue.csv"
REQUIRED = ("book_id", "copy_code", "title")
STATUSES = {"": "available", "available": "available", "on loan": "on_loan", "on_loan": "on_loan", "lost": "lost"}


def tidy(value):
    """Trim and collapse repeated spaces."""
    return re.sub(r"\s+", " ", (value or "")).strip()


def isbn_problem(isbn):
    """Return a short reason if an ISBN-10 or ISBN-13 fails its check digit, else None. Blank is allowed."""
    digits = re.sub(r"[\s-]", "", isbn).upper()
    if not digits:
        return None
    if len(digits) == 13 and digits.isdigit():
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits))
        return None if total % 10 == 0 else "check digit does not match (possible typo)"
    if len(digits) == 10 and digits[:9].isdigit() and (digits[9].isdigit() or digits[9] == "X"):
        total = sum((10 - i) * (10 if d == "X" else int(d)) for i, d in enumerate(digits))
        return None if total % 11 == 0 else "check digit does not match (possible typo)"
    return "not 10 or 13 digits"


def read_catalogue(path):
    """Read and check the CSV. Returns (rows, errors, warnings). Rows are only usable if errors is empty."""
    errors, warnings, rows, seen = [], [], [], set()
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = [tidy(h).lower() for h in (reader.fieldnames or [])]
        missing = [column for column in REQUIRED if column not in headers]
        if missing:
            return [], [f"Missing column(s): {', '.join(missing)}"], []
        for line, raw in enumerate(reader, start=2):
            row = {tidy(k).lower(): tidy(v) for k, v in raw.items() if k}
            if not any(row.values()):
                continue                                   # skip blank lines
            code = row["copy_code"].upper()
            book_id = row["book_id"].upper()
            label = f"Line {line} ({code or 'no copy code'})"
            for column in REQUIRED:
                if not row.get(column):
                    errors.append(f"{label}: {column} is empty")
            if code and book_id and not code.startswith(book_id + "-"):
                errors.append(f"{label}: copy code should start with its book_id ({book_id}-)")
            if code in seen:
                errors.append(f"{label}: copy code appears twice")
            seen.add(code)
            status = STATUSES.get(row.get("status", "").lower())
            if status is None:
                errors.append(f"{label}: status '{row['status']}' should be Available, On loan or Lost")
            problem = isbn_problem(row.get("isbn", ""))
            if problem:
                warnings.append(f"{label}: ISBN {row['isbn']} - {problem}")
            rows.append({"book_id": book_id, "copy_code": code, "title": row["title"],
                         "author": row.get("author", ""), "edition": row.get("edition", ""), "isbn": re.sub(r"[\s-]", "", row.get("isbn", "")),
                         "shelf": row.get("shelf", ""), "status": status or "available"})
    # the same book_id must have the same title on every copy
    titles, editions = {}, {}
    for row in rows:
        if titles.setdefault(row["book_id"], row["title"]).lower() != row["title"].lower():
            errors.append(f"{row['copy_code']}: title differs from other copies of {row['book_id']}")
        if editions.setdefault(row["book_id"], row["edition"]).lower() != row["edition"].lower():
            errors.append(f"{row['copy_code']}: edition differs from other copies of {row['book_id']} "
                          "(a different edition needs its own book_id)")
    return rows, errors, warnings


def load(rows, remove_missing=False, db_path=None):
    """Write checked rows to the database. Returns a summary dictionary."""
    summary = {"books_added": 0, "books_updated": 0, "copies_added": 0, "removed": [], "kept": []}
    connection = db.get_connection(db_path)
    try:
        for row in rows:
            book = connection.execute("SELECT id FROM books WHERE book_id = ?", (row["book_id"],)).fetchone()
            if book is None:
                book_pk = connection.execute(
                    "INSERT INTO books (book_id, title, author, edition, isbn, shelf) VALUES (?, ?, ?, ?, ?, ?)",
                    (row["book_id"], row["title"], row["author"], row["edition"] or None, row["isbn"],
                     row["shelf"])).lastrowid
                summary["books_added"] += 1
            else:
                book_pk = book["id"]
                edition = row["edition"] or None
                changed = connection.execute(
                    "UPDATE books SET title = ?, author = ?, edition = ?, isbn = ?, shelf = ? WHERE id = ? AND "
                    "(title IS NOT ? OR author IS NOT ? OR edition IS NOT ? OR isbn IS NOT ? OR shelf IS NOT ?)",
                    (row["title"], row["author"], edition, row["isbn"], row["shelf"], book_pk,
                     row["title"], row["author"], edition, row["isbn"], row["shelf"])).rowcount
                summary["books_updated"] += changed
            copy = connection.execute("SELECT id, status FROM copies WHERE copy_code = ?",
                                      (row["copy_code"],)).fetchone()
            if copy is None:
                connection.execute("INSERT INTO copies (book_id, copy_code, status) VALUES (?, ?, ?)",
                                   (book_pk, row["copy_code"], row["status"]))
                summary["copies_added"] += 1
            elif copy["status"] != "on_loan" and row["status"] != "on_loan":
                connection.execute("UPDATE copies SET book_id = ?, status = ? WHERE id = ?",
                                   (book_pk, row["status"], copy["id"]))

        if remove_missing:
            wanted = {row["copy_code"] for row in rows}
            for copy in connection.execute("SELECT id, copy_code FROM copies").fetchall():
                if copy["copy_code"] in wanted:
                    continue
                used = connection.execute("SELECT 1 FROM loans WHERE copy_id = ? LIMIT 1", (copy["id"],)).fetchone()
                if used:
                    summary["kept"].append(copy["copy_code"])
                else:
                    connection.execute("DELETE FROM copies WHERE id = ?", (copy["id"],))
                    summary["removed"].append(copy["copy_code"])
            connection.execute("DELETE FROM books WHERE id NOT IN (SELECT book_id FROM copies)")
        connection.commit()
    finally:
        connection.close()
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Load the library catalogue into the database.")
    parser.add_argument("csv", nargs="?", type=Path, default=DEFAULT_CSV, help="Catalogue CSV (default data/catalogue.csv)")
    parser.add_argument("--dry-run", action="store_true", help="Check the file only")
    parser.add_argument("--remove-missing", action="store_true", help="Remove copies not in the CSV (keeps loan history)")
    args = parser.parse_args(argv)

    if not args.csv.is_file():
        parser.error(f"File not found: {args.csv}")
    rows, errors, warnings = read_catalogue(args.csv)
    print(f"{len(rows)} copies read from {args.csv.name}")
    for warning in warnings:
        print(f"  Check: {warning}")
    if errors:
        for error in errors:
            print(f"  Error: {error}")
        print("Nothing loaded. Fix the errors above and run again.")
        return 1
    if args.dry_run:
        print("Dry run: the file is fine to load.")
        return 0

    db.initialize_database()
    s = load(rows, remove_missing=args.remove_missing)
    print(f"Loaded: {s['books_added']} books added, {s['books_updated']} updated, {s['copies_added']} copies added.")
    if s["removed"]:
        print(f"Removed (not in the CSV): {', '.join(s['removed'])}")
    if s["kept"]:
        print(f"Kept because they have loan history: {', '.join(s['kept'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
