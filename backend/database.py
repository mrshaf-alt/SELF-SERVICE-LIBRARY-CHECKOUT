import sqlite3
from pathlib import Path

# Database file will be stored inside the backend folder
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "library.db"


def get_connection():
    """Create and return a connection to the SQLite database."""
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    """Create the tables needed for the library loan system."""
    connection = get_connection()
    cursor = connection.cursor()

    # Books table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_code TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            author TEXT,
            category TEXT,
            available INTEGER NOT NULL DEFAULT 1
        )
    """)

    # Users table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_code TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT,
            phone TEXT
        )
    """)

    # Loans table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS loans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            borrow_date TEXT NOT NULL,
            due_date TEXT NOT NULL,
            return_date TEXT,
            status TEXT NOT NULL DEFAULT 'borrowed',
            fine REAL NOT NULL DEFAULT 0,
            FOREIGN KEY (book_id) REFERENCES books(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    # Settings table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)

    # Default fine per overdue day
    cursor.execute("""
        INSERT OR IGNORE INTO settings (key, value)
        VALUES ('daily_fine', '100')
    """)

    connection.commit()
    connection.close()


def add_book(book_code, title, author="", category=""):
    """Add a new book to the database."""
    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute("""
            INSERT INTO books (book_code, title, author, category)
            VALUES (?, ?, ?, ?)
        """, (book_code, title, author, category))

        connection.commit()
        return True, "Book added successfully."

    except sqlite3.IntegrityError:
        return False, "A book with this code already exists."

    finally:
        connection.close()


def add_user(user_code, full_name, email="", phone=""):
    """Add a new library user."""
    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute("""
            INSERT INTO users (user_code, full_name, email, phone)
            VALUES (?, ?, ?, ?)
        """, (user_code, full_name, email, phone))

        connection.commit()
        return True, "User added successfully."

    except sqlite3.IntegrityError:
        return False, "A user with this code already exists."

    finally:
        connection.close()


def get_books():
    """Return all books."""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute("""
        SELECT *
        FROM books
        ORDER BY title
    """)

    books = cursor.fetchall()
    connection.close()

    return books


def get_users():
    """Return all users."""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute("""
        SELECT *
        FROM users
        ORDER BY full_name
    """)

    users = cursor.fetchall()
    connection.close()

    return users


if __name__ == "__main__":
    initialize_database()
    print("Library database initialized successfully.")
    print(f"Database location: {DB_PATH}")