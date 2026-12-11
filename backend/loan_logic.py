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

        due_date = today + timedelta(days=int(get_setting("loan_days", db_path)))
        connection.execute(
            "INSERT INTO loans (user_id, copy_id, loan_date, due_date, confirmed_by_staff) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, copy["id"], str(today), str(due_date), confirmed_by))
        connection.execute("UPDATE copies SET status = 'on_loan' WHERE id = ?", (copy["id"],))
        connection.commit()
        return True, f"Borrowed. Due on {due_date}.", due_date
    finally:
        connection.close()


def return_book(copy_code, today=None, db_path=None):
    """Close the open loan for a copy and create a fine if it is late. Returns (success, message, fine)."""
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
        connection.commit()
        message = "Returned on time." if fine == 0 else f"Returned {days_overdue} days late. Fine: {fine:.0f}."
        return True, message, fine
    finally:
        connection.close()


def renew_loan(loan_id, today=None, db_path=None):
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
        connection.commit()
        return True, f"Renewed. New due date {new_due}.", new_due
    finally:
        connection.close()


def waive_fine(staff_id, fine_id, reason, db_path=None):
    """Staff waive a fine case by case. A reason is required and recorded in the audit log."""
    if not reason.strip():
        return False, "A reason is required."
    connection = get_connection(db_path)
    connection.execute(
        "UPDATE fines SET status = 'waived', waived_by = ?, waive_reason = ? WHERE id = ?",
        (staff_id, reason, fine_id))
    write_audit(connection, staff_id, "waive_fine", f"fine:{fine_id}", reason)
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
