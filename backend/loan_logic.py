"""Borrow, return, renew and fine logic. All rules come from the settings table."""
from datetime import date, timedelta

from database import get_connection, get_setting, write_audit


def calculate_fine(days_overdue, grace_days, fine_per_day, max_fine):
    """Fine = (days overdue minus grace) x daily rate, never more than max_fine."""
    chargeable = days_overdue - grace_days
    if chargeable <= 0:
        return 0.0
    return min(chargeable * fine_per_day, max_fine)


def borrow_book(user_id, copy_code, confirmed_by=None, today=None, db_path=None):
    """Log a loan. Returns (success, message, due_date). Uses the server date, never the device's."""
    today = today or date.today()
    connection = get_connection(db_path)
    try:
        user = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if user is None:
            return False, "User not found.", None
        if user["status"] != "approved":
            return False, "This card is not approved. See library staff.", None

        copy = connection.execute("SELECT * FROM copies WHERE copy_code = ?", (copy_code,)).fetchone()
        if copy is None:
            return False, "Book copy not found.", None
        if copy["status"] != "available":
            return False, "This book is already borrowed.", None

        on_loan = connection.execute("SELECT COUNT(*) FROM loans WHERE user_id = ? AND return_date IS NULL",
                                     (user_id,)).fetchone()[0]
        limit = int(get_setting("max_loans", db_path))
        if on_loan >= limit:
            return False, f"You already have {on_loan} book(s) on loan, the most allowed. Return one first.", None

        due_date = today + timedelta(days=int(get_setting("loan_days", db_path)))
        connection.execute(
            "INSERT INTO loans (user_id, copy_id, loan_date, due_date, confirmed_by_staff) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, copy["id"], str(today), str(due_date), confirmed_by))
        connection.execute("UPDATE copies SET status = 'on_loan' WHERE id = ?", (copy["id"],))
        where = "at the desk" if confirmed_by else "self-service with library card"
        write_audit(connection, confirmed_by, "borrow", f"user:{user_id}",
                    f"{copy_code}, due {due_date}, {where}")
        connection.commit()
        return True, f"Borrowed. Due on {due_date}.", due_date
    finally:
        connection.close()


def return_book(copy_code, today=None, db_path=None, staff_id=None):
    """Close the open loan for a copy and create a fine if it is late. Returns (success, message, fine).
    staff_id is the staff member who took the book back at the desk (None at the kiosk)."""
    today = today or date.today()
    connection = get_connection(db_path)
    try:
        loan = connection.execute(
            "SELECT loans.* FROM loans JOIN copies ON copies.id = loans.copy_id "
            "WHERE copies.copy_code = ? AND loans.return_date IS NULL", (copy_code,)).fetchone()
        if loan is None:
            return False, "No open loan for this copy.", 0.0

        due_date = date.fromisoformat(loan["due_date"])
        days_overdue = max((today - due_date).days, 0)
        fine = calculate_fine(
            days_overdue,
            get_setting("grace_days", db_path),
            get_setting("fine_per_day", db_path),
            get_setting("max_fine", db_path))

        connection.execute("UPDATE loans SET return_date = ? WHERE id = ?", (str(today), loan["id"]))
        connection.execute("UPDATE copies SET status = 'available' WHERE id = ?", (loan["copy_id"],))
        if fine > 0:
            connection.execute(
                "INSERT INTO fines (loan_id, days_overdue, amount) VALUES (?, ?, ?)",
                (loan["id"], days_overdue, fine))
        details = f"{copy_code}, " + ("on time" if fine == 0 else f"{days_overdue} days late, fine NGN {fine:.0f}")
        write_audit(connection, staff_id, "return", f"user:{loan['user_id']}",
                    details + (", at the desk" if staff_id else ", self-service"))
        connection.commit()
        message = "Returned on time." if fine == 0 else f"Returned {days_overdue} days late. Fine: {fine:.0f}."
        return True, message, fine
    finally:
        connection.close()


def renew_loan(loan_id, today=None, db_path=None, staff_id=None):
    """Extend a loan by one loan period. Not allowed when overdue or past the renewal limit."""
    today = today or date.today()
    connection = get_connection(db_path)
    try:
        loan = connection.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
        if loan is None or loan["return_date"] is not None:
            return False, "No open loan found.", None
        if date.fromisoformat(loan["due_date"]) < today:
            return False, "Overdue books cannot be renewed. Return it and pay any fine.", None
        if loan["renewals"] >= int(get_setting("max_renewals", db_path)):
            return False, "Renewal limit reached.", None
        new_due = date.fromisoformat(loan["due_date"]) + timedelta(days=int(get_setting("loan_days", db_path)))
        connection.execute("UPDATE loans SET due_date = ?, renewals = renewals + 1 WHERE id = ?",
                           (str(new_due), loan_id))
        write_audit(connection, staff_id, "renew", f"user:{loan['user_id']}", f"loan {loan_id}, new due date {new_due}")
        connection.commit()
        return True, f"Renewed. New due date {new_due}.", new_due
    finally:
        connection.close()


def _fine_owner(connection, fine_id):
    row = connection.execute("SELECT loans.user_id FROM fines JOIN loans ON loans.id = fines.loan_id "
                             "WHERE fines.id = ?", (fine_id,)).fetchone()
    return row["user_id"] if row else "?"


def waive_fine(staff_id, fine_id, reason, db_path=None):
    """Staff waive a fine case by case. A reason is required and recorded in the audit log."""
    if not reason.strip():
        return False, "A reason is required."
    connection = get_connection(db_path)
    connection.execute(
        "UPDATE fines SET status = 'waived', waived_by = ?, waive_reason = ? WHERE id = ?",
        (staff_id, reason, fine_id))
    write_audit(connection, staff_id, "waive_fine", f"user:{_fine_owner(connection, fine_id)}",
                f"fine {fine_id}: {reason}")
    connection.commit()
    connection.close()
    return True, "Fine waived."


def get_user_loans(user_id, db_path=None):
    """All loans for a user, with book title, due date, and any fine."""
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT loans.id, books.title, copies.copy_code, loans.loan_date, loans.due_date, "
        "loans.return_date, fines.amount AS fine, fines.status AS fine_status "
        "FROM loans JOIN copies ON copies.id = loans.copy_id JOIN books ON books.id = copies.book_id "
        "LEFT JOIN fines ON fines.loan_id = loans.id WHERE loans.user_id = ? ORDER BY loans.id DESC",
        (user_id,)).fetchall()
    connection.close()
    return rows


def get_all_loans(db_path=None):
    """Every loan, newest first, with the borrower's code and the book title."""
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT loans.id, users.user_code, users.full_name, books.title, copies.copy_code, "
        "loans.loan_date, loans.due_date, loans.return_date, loans.renewals "
        "FROM loans JOIN users ON users.id = loans.user_id JOIN copies ON copies.id = loans.copy_id "
        "JOIN books ON books.id = copies.book_id ORDER BY loans.id DESC").fetchall()
    connection.close()
    return rows


def get_fines(user_id=None, status=None, db_path=None):
    """Fines with borrower and book details. Filter by user, by status ('unpaid', 'paid', 'waived'), or both."""
    query = ("SELECT fines.*, users.id AS user_id, users.user_code, books.title, copies.copy_code "
             "FROM fines JOIN loans ON loans.id = fines.loan_id JOIN users ON users.id = loans.user_id "
             "JOIN copies ON copies.id = loans.copy_id JOIN books ON books.id = copies.book_id WHERE 1 = 1")
    params = []
    if user_id is not None:
        query += " AND users.id = ?"
        params.append(user_id)
    if status is not None:
        query += " AND fines.status = ?"
        params.append(status)
    connection = get_connection(db_path)
    rows = connection.execute(query + " ORDER BY fines.id DESC", params).fetchall()
    connection.close()
    return rows


def record_fine_payment(fine_id, staff_id=None, db_path=None):
    """Mark an unpaid fine as paid. staff_id is None when the payment is recorded from the user's side."""
    connection = get_connection(db_path)
    try:
        fine = connection.execute("SELECT * FROM fines WHERE id = ?", (fine_id,)).fetchone()
        if fine is None:
            return False, "Fine not found."
        if fine["status"] != "unpaid":
            return False, f"This fine is already {fine['status']}."
        connection.execute("UPDATE fines SET status = 'paid' WHERE id = ?", (fine_id,))
        write_audit(connection, staff_id, "fine_paid", f"user:{_fine_owner(connection, fine_id)}",
                    f"fine {fine_id}, NGN {fine['amount']:.0f}")
        connection.commit()
        return True, "Fine marked as paid."
    finally:
        connection.close()


# ---------- vision matches ----------
def _pick_available_copy(copy_code, allow_sibling=True, db_path=None):
    """Return an available copy_code for this title (the matched copy if available, else an available sibling copy).
    Returns (resolved_code_or_None, total_copies)."""
    connection = get_connection(db_path)
    try:
        copy = connection.execute(
            "SELECT id, book_id, copy_code, status FROM copies WHERE copy_code = ?",
            (copy_code,),
        ).fetchone()
        if copy is None:
            return None, 0
        total = connection.execute(
            "SELECT COUNT(*) FROM copies WHERE book_id = ?", (copy["book_id"],)
        ).fetchone()[0]
        if copy["status"] == "available":
            return copy["copy_code"], total
        if allow_sibling:
            sibling = connection.execute(
                "SELECT copy_code FROM copies WHERE book_id = ? AND status = 'available' "
                "ORDER BY copy_code ASC LIMIT 1",
                (copy["book_id"],),
            ).fetchone()
            if sibling is not None:
                return sibling["copy_code"], total
        return None, total
    finally:
        connection.close()


def checkout_from_match(user_id, match, image_path=None, today=None, db_path=None):
    """Entry point for the vision system. match = {"copy_code", "confidence", "top3": [[code, conf], ...]}.
    At or above the match_threshold setting the loan is logged; below it the match is flagged for staff.
    For cover matches on multi-copy titles, automatically selects an available sibling copy (e.g. BK001-B)
    when the matched copy is already out; refuses immediately if all copies are already borrowed.
    Returns (success, message, status) where status is 'borrowed', 'flagged' or 'refused'."""
    threshold = get_setting("match_threshold", db_path)
    conf = float(match.get("confidence") or 0.0)
    sim = float(match.get("similarity") or 0.0)
    copy_code = match.get("copy_code")
    allow_sibling = match.get("method") != "barcode"

    if conf >= threshold:
        resolved, total = _pick_available_copy(copy_code, allow_sibling=allow_sibling, db_path=db_path)
        if resolved is None and total > 0:
            msg = "All copies of this book are currently borrowed." if total > 1 else "This book is already borrowed."
            return False, msg, "refused"
        target_code = resolved or copy_code
        match["copy_code"] = target_code
        ok, message, _ = borrow_book(user_id, target_code, today=today, db_path=db_path)
        return ok, message, "borrowed" if ok else "refused"

    # Refuse already-borrowed books directly instead of queueing them for staff review,
    # unless the matcher itself flagged an ambiguous top-2 tie or OCR conflict.
    ambiguous = match.get("flag_reason") in ("close_top2_margin", "ocr_conflict")
    if copy_code and not ambiguous and (conf >= 0.60 or sim >= 0.65):
        resolved, total = _pick_available_copy(copy_code, allow_sibling=allow_sibling, db_path=db_path)
        if resolved is None and total > 0:
            msg = "All copies of this book are currently borrowed." if total > 1 else "This book is already borrowed."
            return False, msg, "refused"

    ok, message = flag_checkout(user_id, match["top3"], image_path, db_path=db_path)
    return ok, message, "flagged" if ok else "refused"


def flag_checkout(user_id, top3, image_path=None, db_path=None):
    """Store an uncertain match for staff review. top3 = [[copy_code, confidence], ...], best first."""
    if not top3:
        return False, "No guesses to review."
    guesses = (list(top3) + [[None, None]] * 3)[:3]
    connection = get_connection(db_path)
    try:
        connection.execute(
            "INSERT INTO flagged_checkouts (user_id, guess_1, conf_1, guess_2, conf_2, guess_3, conf_3, image_path) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, guesses[0][0], guesses[0][1], guesses[1][0], guesses[1][1],
             guesses[2][0], guesses[2][1], image_path))
        connection.commit()
        return True, "Not sure which book this is. Library staff will confirm it."
    finally:
        connection.close()


def get_flagged_checkouts(status="pending_review", db_path=None):
    """Flagged matches with the borrower's code and the title for each guess."""
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT f.*, users.user_code, users.full_name, "
        "(SELECT title FROM books JOIN copies ON copies.book_id = books.id WHERE copy_code = f.guess_1) AS title_1, "
        "(SELECT title FROM books JOIN copies ON copies.book_id = books.id WHERE copy_code = f.guess_2) AS title_2, "
        "(SELECT title FROM books JOIN copies ON copies.book_id = books.id WHERE copy_code = f.guess_3) AS title_3 "
        "FROM flagged_checkouts f JOIN users ON users.id = f.user_id "
        "WHERE f.status = ? ORDER BY f.id", (status,)).fetchall()
    connection.close()
    return rows


def confirm_flagged_checkout(staff_id, flag_id, copy_code, today=None, db_path=None):
    """Staff pick the right copy for a flagged match. This logs the loan, marked as confirmed by that staff member."""
    connection = get_connection(db_path)
    flag = connection.execute("SELECT * FROM flagged_checkouts WHERE id = ?", (flag_id,)).fetchone()
    connection.close()
    if flag is None or flag["status"] != "pending_review":
        return False, "This flagged checkout is not waiting for review."

    ok, message, _ = borrow_book(flag["user_id"], copy_code, confirmed_by=staff_id, today=today, db_path=db_path)
    if not ok:
        return False, message

    connection = get_connection(db_path)
    connection.execute(
        "UPDATE flagged_checkouts SET status = 'confirmed', confirmed_copy_code = ?, reviewed_by = ? WHERE id = ?",
        (copy_code, staff_id, flag_id))
    write_audit(connection, staff_id, "confirm_match", f"flag:{flag_id}", copy_code)
    connection.commit()
    connection.close()
    return True, f"Confirmed {copy_code}. {message}"


def reject_flagged_checkout(staff_id, flag_id, reason, db_path=None):
    """Staff close a flagged match without a loan (wrong book, no book, test scan). A reason is required."""
    if not reason.strip():
        return False, "A reason is required."
    connection = get_connection(db_path)
    try:
        updated = connection.execute(
            "UPDATE flagged_checkouts SET status = 'rejected', reviewed_by = ? "
            "WHERE id = ? AND status = 'pending_review'", (staff_id, flag_id)).rowcount
        if updated == 0:
            return False, "This flagged checkout is not waiting for review."
        write_audit(connection, staff_id, "reject_match", f"flag:{flag_id}", reason)
        connection.commit()
        return True, "Flagged checkout rejected."
    finally:
        connection.close()


def get_loans_for_reminders(overdue_only=False, today=None, db_path=None):
    """Books still out, with the borrower's email, days overdue and the fine so far
    (the fine is only recorded when the book comes back; this is what it would be today)."""
    today = today or date.today()
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT loans.id AS loan_id, users.user_code, users.full_name, users.email, books.title, "
        "copies.copy_code, loans.due_date FROM loans JOIN users ON users.id = loans.user_id "
        "JOIN copies ON copies.id = loans.copy_id JOIN books ON books.id = copies.book_id "
        "WHERE loans.return_date IS NULL ORDER BY loans.due_date, loans.id").fetchall()
    connection.close()
    grace, per_day, cap = (get_setting(name, db_path) for name in ("grace_days", "fine_per_day", "max_fine"))
    result = []
    for row in rows:
        days = max(0, (today - date.fromisoformat(row["due_date"][:10])).days)
        if overdue_only and days == 0:
            continue
        result.append({**dict(row), "days_overdue": days,
                       "fine_so_far": calculate_fine(days, grace, per_day, cap)})
    return result

