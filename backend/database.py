"""Database layer for Group 5 Self-Service Library Checkout.
Tables come from schema.sql (the single source of truth).
Every function returns (success, message) or (success, message, data) so the app can show the message."""
import os
import sqlite3
import secrets
import hashlib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("LIBRARY_DB", BASE_DIR / "library.db"))
SCHEMA_PATH = BASE_DIR / "schema.sql"


def get_connection(db_path=None):
    """Create and return a connection to the SQLite database."""
    connection = sqlite3.connect(db_path or DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(db_path=None):
    """Create all tables from schema.sql (safe to run more than once)."""
    connection = get_connection(db_path)
    connection.executescript(SCHEMA_PATH.read_text())
    connection.commit()
    connection.close()


# ---------- passwords ----------
def hash_password(password):
    salt = secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000).hex()
    return f"{salt}${digest}"


def check_password(password, stored):
    salt, digest = stored.split("$")
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000).hex() == digest


# ---------- settings and audit ----------
def get_setting(key, db_path=None):
    connection = get_connection(db_path)
    row = connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    connection.close()
    return float(row["value"])


def set_setting(staff_id, key, value, db_path=None):
    connection = get_connection(db_path)
    connection.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    write_audit(connection, staff_id, "change_setting", key, str(value))
    connection.commit()
    connection.close()
    return True, "Setting updated."


def write_audit(connection, staff_id, action, target="", details=""):
    connection.execute(
        "INSERT INTO audit_log (staff_id, action, target, details) VALUES (?, ?, ?, ?)",
        (staff_id, action, target, details))


# ---------- staff ----------
def add_staff(username, password, full_name=""):
    connection = get_connection()
    try:
        connection.execute("INSERT INTO staff (username, password_hash, full_name) VALUES (?, ?, ?)",
                           (username, hash_password(password), full_name))
        connection.commit()
        return True, "Staff added."
    except sqlite3.IntegrityError:
        return False, "That staff username already exists."
    finally:
        connection.close()


# ---------- catalogue ----------
def add_book(book_id, title, author, isbn, shelf, copy_code, db_path=None):
    """Add a book and its first physical copy (copy_code like BK001-A)."""
    connection = get_connection(db_path)
    try:
        cursor = connection.execute(
            "INSERT INTO books (book_id, title, author, isbn, shelf) VALUES (?, ?, ?, ?, ?)",
            (book_id, title, author, isbn, shelf))
        connection.execute("INSERT INTO copies (book_id, copy_code) VALUES (?, ?)",
                           (cursor.lastrowid, copy_code))
        connection.commit()
        return True, "Book added successfully."
    except sqlite3.IntegrityError:
        return False, "A book or copy with this code already exists."
    finally:
        connection.close()


def add_copy(book_id, copy_code, db_path=None):
    """Add another physical copy of a book already in the catalogue (book_id like BK001)."""
    connection = get_connection(db_path)
    try:
        book = connection.execute("SELECT id FROM books WHERE book_id = ?", (book_id,)).fetchone()
        if book is None:
            return False, "Book not found."
        connection.execute("INSERT INTO copies (book_id, copy_code) VALUES (?, ?)", (book["id"], copy_code))
        connection.commit()
        return True, "Copy added."
    except sqlite3.IntegrityError:
        return False, "That copy code already exists."
    finally:
        connection.close()


def get_books(db_path=None):
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT books.*, copies.copy_code, copies.status AS copy_status "
        "FROM books JOIN copies ON copies.book_id = books.id ORDER BY books.book_id").fetchall()
    connection.close()
    return rows


# ---------- users and cards ----------
def register_user(username, password, full_name="", photo_path="", db_path=None):
    """Register a new user. Status starts as 'pending' until staff approve."""
    user_code = "LIB" + secrets.token_hex(3).upper()
    qr_token = secrets.token_urlsafe(24)             # unguessable, goes inside the QR
    connection = get_connection(db_path)
    try:
        cursor = connection.execute(
            "INSERT INTO users (user_code, qr_token, username, password_hash, full_name, photo_path) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_code, qr_token, username, hash_password(password), full_name, photo_path))
        connection.commit()
        return True, "Registered. Waiting for staff approval.", {
            "user_id": cursor.lastrowid, "user_code": user_code, "qr_token": qr_token}
    except sqlite3.IntegrityError:
        return False, "That username already exists.", None
    finally:
        connection.close()


def set_user_status(staff_id, user_id, status, db_path=None):
    """Staff approve, deactivate or re-approve a card. Logged in the audit log."""
    if status not in ("pending", "approved", "deactivated"):
        return False, "Invalid status."
    connection = get_connection(db_path)
    connection.execute("UPDATE users SET status = ? WHERE id = ?", (status, user_id))
    write_audit(connection, staff_id, f"user_{status}", f"user:{user_id}")
    connection.commit()
    connection.close()
    return True, f"User is now {status}."


def get_user_by_qr(qr_token, db_path=None):
    """Return the user only if the card exists AND is approved, otherwise None."""
    connection = get_connection(db_path)
    row = connection.execute(
        "SELECT * FROM users WHERE qr_token = ? AND status = 'approved'", (qr_token,)).fetchone()
    connection.close()
    return row


def get_users(db_path=None):
    connection = get_connection(db_path)
    rows = connection.execute("SELECT * FROM users ORDER BY full_name").fetchall()
    connection.close()
    return rows


if __name__ == "__main__":
    initialize_database()
    print("Library database initialized successfully.")
