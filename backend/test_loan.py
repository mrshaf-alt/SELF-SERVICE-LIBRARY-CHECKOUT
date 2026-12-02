from database import get_connection
from loan_logic import borrow_book, return_book, renew_book


connection = get_connection()
cursor = connection.cursor()

# Find our test book
cursor.execute(
    "SELECT id FROM books WHERE book_code = ?",
    ("TEST001",)
)
book = cursor.fetchone()

# Find our test user
cursor.execute(
    "SELECT id FROM users WHERE user_code = ?",
    ("USER001",)
)
user = cursor.fetchone()

connection.close()

if book is None or user is None:
    print("Test book or test user was not found.")
else:
    book_id = book["id"]
    user_id = user["id"]

    # Check whether this book already has an active loan
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT id FROM loans
        WHERE book_id = ? AND status = 'borrowed'
        """,
        (book_id,)
    )

    active_loan = cursor.fetchone()
    connection.close()

    # If already borrowed from an earlier test, return it first
    if active_loan:
        return_book(active_loan["id"])

    # Borrow the book
    success, message = borrow_book(book_id, user_id)
    print("BORROW:", message)

    if success:
        # Find the new loan
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT id FROM loans
            WHERE book_id = ? AND user_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (book_id, user_id)
        )

        loan = cursor.fetchone()
        connection.close()

        if loan:
            loan_id = loan["id"]

            # Test renewal
            success, message = renew_book(loan_id)
            print("RENEW:", message)

            # Test return
            success, message = return_book(loan_id)
            print("RETURN:", message)

print("\nBorrow, renewal and return tests completed.")