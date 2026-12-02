from datetime import date, timedelta
from database import get_connection


# Library settings
LOAN_PERIOD_DAYS = 14
DAILY_FINE = 100


def borrow_book(book_id, user_id):
    """Borrow an available book."""

    connection = get_connection()
    cursor = connection.cursor()

    # Check whether the book exists and is available
    cursor.execute(
        "SELECT * FROM books WHERE id = ?",
        (book_id,)
    )
    book = cursor.fetchone()

    if book is None:
        connection.close()
        return False, "Book not found."

    if book["available"] == 0:
        connection.close()
        return False, "This book is already borrowed."

    # Check that the user exists
    cursor.execute(
        "SELECT * FROM users WHERE id = ?",
        (user_id,)
    )
    user = cursor.fetchone()

    if user is None:
        connection.close()
        return False, "User not found."

    borrow_date = date.today()
    due_date = borrow_date + timedelta(days=LOAN_PERIOD_DAYS)

    # Create loan record
    cursor.execute(
        """
        INSERT INTO loans
        (book_id, user_id, borrow_date, due_date, status, fine)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            book_id,
            user_id,
            borrow_date.isoformat(),
            due_date.isoformat(),
            "borrowed",
            0
        )
    )

    # Mark book as unavailable
    cursor.execute(
        "UPDATE books SET available = 0 WHERE id = ?",
        (book_id,)
    )

    connection.commit()
    connection.close()

    return True, f"Book borrowed successfully. Due date: {due_date}"


def return_book(loan_id):
    """Return a borrowed book and calculate any overdue fine."""

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT * FROM loans WHERE id = ?",
        (loan_id,)
    )
    loan = cursor.fetchone()

    if loan is None:
        connection.close()
        return False, "Loan record not found."

    if loan["status"] == "returned":
        connection.close()
        return False, "This book has already been returned."

    return_date = date.today()
    due_date = date.fromisoformat(loan["due_date"])

    overdue_days = max(0, (return_date - due_date).days)
    fine = overdue_days * DAILY_FINE

    # Update loan
    cursor.execute(
        """
        UPDATE loans
        SET return_date = ?, status = ?, fine = ?
        WHERE id = ?
        """,
        (
            return_date.isoformat(),
            "returned",
            fine,
            loan_id
        )
    )

    # Make the book available again
    cursor.execute(
        "UPDATE books SET available = 1 WHERE id = ?",
        (loan["book_id"],)
    )

    connection.commit()
    connection.close()

    return True, f"Book returned. Fine: ₦{fine:,.2f}"


def renew_book(loan_id):
    """Renew a borrowed book for another 14 days."""

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT * FROM loans WHERE id = ?",
        (loan_id,)
    )
    loan = cursor.fetchone()

    if loan is None:
        connection.close()
        return False, "Loan record not found."

    if loan["status"] != "borrowed":
        connection.close()
        return False, "Only active loans can be renewed."

    current_due_date = date.fromisoformat(loan["due_date"])
    new_due_date = current_due_date + timedelta(days=LOAN_PERIOD_DAYS)

    cursor.execute(
        """
        UPDATE loans
        SET due_date = ?
        WHERE id = ?
        """,
        (
            new_due_date.isoformat(),
            loan_id
        )
    )

    connection.commit()
    connection.close()

    return True, f"Book renewed. New due date: {new_due_date}"


def get_active_loans():
    """Get all currently borrowed books."""

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT
            loans.id,
            books.book_code,
            books.title,
            users.user_code,
            users.full_name,
            loans.borrow_date,
            loans.due_date,
            loans.status,
            loans.fine
        FROM loans
        JOIN books ON loans.book_id = books.id
        JOIN users ON loans.user_id = users.id
        WHERE loans.status = 'borrowed'
        ORDER BY loans.due_date
        """
    )

    loans = cursor.fetchall()
    connection.close()

    return loans


def calculate_current_fine(loan_id):
    """Calculate the fine for an active overdue loan."""

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT * FROM loans WHERE id = ?",
        (loan_id,)
    )
    loan = cursor.fetchone()

    connection.close()

    if loan is None:
        return None

    if loan["status"] == "returned":
        return loan["fine"]

    today = date.today()
    due_date = date.fromisoformat(loan["due_date"])

    overdue_days = max(0, (today - due_date).days)

    return overdue_days * DAILY_FINE