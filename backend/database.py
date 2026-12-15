"""Database layer for Group 5 Self-Service Library Checkout.
Tables come from schema.sql (the single source of truth).
Every function returns (success, message) or (success, message, data) so the app can show the message."""
import io
import os
import re
import sqlite3
import secrets
import hashlib
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("LIBRARY_DB", BASE_DIR / "library.db"))
SCHEMA_PATH = BASE_DIR / "schema.sql"
# passport photos are personal data: this folder is in .gitignore and must never be uploaded to GitHub
PHOTO_DIR = Path(os.environ.get("LIBRARY_PHOTOS", BASE_DIR / "photos"))
MAX_PHOTO_BYTES = 5 * 1024 * 1024
# camera crops of uncertain book matches, shown to staff on the review tab (also in .gitignore)
CROP_DIR = Path(os.environ.get("LIBRARY_CROPS", BASE_DIR / "crops"))


def get_connection(db_path=None):
    """Create and return a connection to the SQLite database."""
    connection = sqlite3.connect(db_path or DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


# columns added after the first version of the users table
NEW_USER_COLUMNS = ("email", "phone", "address")
NEW_STAFF_COLUMNS = ("email", "department")
NEW_BOOK_COLUMNS = ("edition",)


def initialize_database(db_path=None):
    """Create all tables from schema.sql (safe to run more than once).
    An existing library.db made before email, phone and address were added gets those columns first."""
    connection = get_connection(db_path)
    for table, columns in (("users", NEW_USER_COLUMNS), ("staff", NEW_STAFF_COLUMNS), ("books", NEW_BOOK_COLUMNS)):
        existing = [row["name"] for row in connection.execute(f"PRAGMA table_info({table})")]
        if existing:
            for column in columns:
                if column not in existing:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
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


# what staff may change, with safe limits (placeholders until the library confirms its rules)
SETTINGS = {
    "loan_days":       {"label": "Loan period (days)",              "whole": True,  "min": 1,   "max": 120},
    "max_renewals":    {"label": "Renewals allowed per loan",       "whole": True,  "min": 0,   "max": 10},
    "max_loans":       {"label": "Books one student may hold",      "whole": True,  "min": 1,   "max": 50},
    "fine_per_day":    {"label": "Fine per day late (NGN)",         "whole": False, "min": 0,   "max": 100000},
    "grace_days":      {"label": "Grace days before fines start",   "whole": True,  "min": 0,   "max": 30},
    "max_fine":        {"label": "Maximum fine per book (NGN)",     "whole": False, "min": 0,   "max": 1000000},
    "match_threshold": {"label": "Camera confidence to lend without staff (0.50 to 0.99)",
                        "whole": False, "min": 0.5, "max": 0.99},
}


def check_setting(key, value):
    """Return (clean value, None) or (None, error message)."""
    rule = SETTINGS.get(key)
    if rule is None:
        return None, f"Unknown setting: {key}"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None, f"{rule['label']}: enter a number."
    if rule["whole"] and number != int(number):
        return None, f"{rule['label']}: enter a whole number."
    if not rule["min"] <= number <= rule["max"]:
        return None, f"{rule['label']}: must be between {rule['min']:g} and {rule['max']:g}."
    return (int(number) if rule["whole"] else round(number, 2)), None


def set_setting(staff_id, key, value, db_path=None):
    """Change one setting after checking it. Every change is written to the audit log with the old value."""
    clean, error = check_setting(key, value)
    if error:
        return False, error
    connection = get_connection(db_path)
    old = connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    connection.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(clean)))
    write_audit(connection, staff_id, "change_setting", key, f"{old['value'] if old else '-'} -> {clean}")
    connection.commit()
    connection.close()
    return True, "Setting updated."


def get_settings(db_path=None):
    """All changeable settings as {key: number}."""
    connection = get_connection(db_path)
    rows = {row["key"]: row["value"] for row in connection.execute("SELECT key, value FROM settings")}
    connection.close()
    return {key: (int(float(rows[key])) if rule["whole"] else float(rows[key]))
            for key, rule in SETTINGS.items() if key in rows}


def write_audit(connection, staff_id, action, target="", details=""):
    connection.execute(
        "INSERT INTO audit_log (staff_id, action, target, details) VALUES (?, ?, ?, ?)",
        (staff_id, action, target, details))


# ---------- staff ----------
def add_staff(username, password, full_name="", db_path=None, email="", department=""):
    connection = get_connection(db_path)
    try:
        taken = connection.execute("SELECT 1 FROM staff WHERE UPPER(username) = UPPER(?)", (username,)).fetchone()
        if taken:
            return False, "That staff username already exists."
        connection.execute(
            "INSERT INTO staff (username, password_hash, full_name, email, department) VALUES (?, ?, ?, ?, ?)",
            (username, hash_password(password), full_name, email or None, department or None))
        connection.commit()
        return True, "Staff added."
    except sqlite3.IntegrityError:
        return False, "That staff username already exists."
    finally:
        connection.close()


def create_staff_account(creator_id, username, password, full_name, email="", department="", db_path=None):
    """A signed-in staff member creates another staff account. Returns (success, message)."""
    username, full_name, email = username.strip(), full_name.strip(), (email or "").strip().lower()
    if not username or not full_name or not password:
        return False, "Full name, staff username and password are required."
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
        return False, "Staff username: 3 to 30 letters, digits, dots, dashes or underscores."
    if len(password) < 8:
        return False, "Staff passwords must be at least 8 characters."
    if email and not EMAIL_PATTERN.match(email):
        return False, "Enter a valid email address, e.g. name@example.com."
    ok, message = add_staff(username, password, full_name, db_path, email, (department or "").strip())
    if ok:
        connection = get_connection(db_path)
        write_audit(connection, creator_id, "staff_created", f"staff:{username}",
                    f"{full_name}" + (f", {department.strip()}" if (department or "").strip() else ""))
        connection.commit()
        connection.close()
        return True, f"Staff account {username} created. They can sign in now."
    return False, message


def get_staff_list(db_path=None):
    connection = get_connection(db_path)
    rows = connection.execute("SELECT id, username, full_name, email, department FROM staff ORDER BY username").fetchall()
    connection.close()
    return rows


# ---------- catalogue ----------
def add_book(book_id, title, author, isbn, shelf, copy_code, db_path=None, edition=""):
    """Add a book and its first physical copy (copy_code like BK001-A)."""
    connection = get_connection(db_path)
    try:
        cursor = connection.execute(
            "INSERT INTO books (book_id, title, author, edition, isbn, shelf) VALUES (?, ?, ?, ?, ?, ?)",
            (book_id, title, author, edition or None, isbn, shelf))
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
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_phone(phone):
    """Remove spaces, dashes and brackets. Returns the number, or None if it is not 7 to 15 digits
    (an optional + at the start is kept, e.g. +2348012345678 or 08012345678)."""
    number = re.sub(r"[\s\-()]", "", phone or "")
    return number if re.fullmatch(r"\+?\d{7,15}", number) else None


def check_registration(username, password, full_name, email, phone, address):
    """Return an error message for the first missing or invalid detail, or None if all are fine."""
    required = {"Full name": full_name, "Username": username, "Password": password,
                "Email": email, "Phone number": phone, "Address": address}
    for label, value in required.items():
        if not (value or "").strip():
            return f"{label} is required."
    if not EMAIL_PATTERN.match(email.strip()):
        return "Enter a valid email address, e.g. name@example.com."
    if clean_phone(phone) is None:
        return "Enter a valid phone number, e.g. 08012345678 or +2348012345678."
    if len(address.strip()) < 5:
        return "Enter your full address."
    return None


def prepare_photo(image_bytes):
    """Check a passport photo (camera snapshot or uploaded JPG/PNG) and shrink it to at most 600 px.
    Returns (jpeg_bytes, None) or (None, error message)."""
    if not image_bytes:
        return None, "A passport photograph is required. Take one with the camera or upload one."
    if len(image_bytes) > MAX_PHOTO_BYTES:
        return None, "The photo is larger than 5 MB. Use a smaller photo."
    try:
        image = Image.open(io.BytesIO(image_bytes))
        image = ImageOps.exif_transpose(image).convert("RGB")   # phone photos: apply their rotation
    except (UnidentifiedImageError, OSError):
        return None, "That file is not a photo. Use a JPG or PNG image."
    if min(image.size) < 100:
        return None, "The photo is too small. Use one at least 100 pixels wide and high."
    image.thumbnail((600, 600))
    output = io.BytesIO()
    image.save(output, "JPEG", quality=88)
    return output.getvalue(), None


def photo_file(photo_path):
    """Full path of a stored photo, or None if there is none."""
    if not photo_path:
        return None
    path = PHOTO_DIR / Path(photo_path).name
    return path if path.exists() else None


def register_user(username, password, full_name, email, phone, address, photo_bytes, db_path=None):
    """Register a new user. Full name, username, password, email, phone, address and a passport
    photo (camera snapshot or upload, as bytes) are all required. Status starts as 'pending' until staff approve."""
    error = check_registration(username, password, full_name, email, phone, address)
    if error:
        return False, error, None
    photo, error = prepare_photo(photo_bytes)
    if error:
        return False, error, None
    user_code = "LIB" + secrets.token_hex(3).upper()
    qr_token = secrets.token_urlsafe(24)             # unguessable, goes inside the QR
    connection = get_connection(db_path)
    try:
        cursor = connection.execute(
            "INSERT INTO users (user_code, qr_token, username, password_hash, full_name, "
            "email, phone, address, photo_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_code, qr_token, username.strip(), hash_password(password), full_name.strip(),
             email.strip().lower(), clean_phone(phone), address.strip(), f"{user_code}.jpg"))
        PHOTO_DIR.mkdir(parents=True, exist_ok=True)
        (PHOTO_DIR / f"{user_code}.jpg").write_bytes(photo)
        connection.commit()
        return True, "Registered. Waiting for staff approval.", {
            "user_id": cursor.lastrowid, "user_code": user_code, "qr_token": qr_token}
    except sqlite3.IntegrityError as error:
        if "email" in str(error).lower():
            return False, "That email is already registered.", None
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


def register_student(staff_id, full_name, email, phone, address, photo_bytes, db_path=None):
    """Library staff register a student at the desk. The account is approved straight away and gets a
    library card code (QR token). Students do not sign in with a password: they use the card at the
    kiosk, so a random password is stored only to satisfy the table. Returns (success, message, info)."""
    email = (email or "").strip().lower()
    ok, message, info = register_user(email, secrets.token_urlsafe(16), full_name, email, phone, address,
                                      photo_bytes, db_path)
    if not ok:
        if "username" in message.lower():                 # the email is the username
            message = "That email is already registered."
        return False, message, None
    connection = get_connection(db_path)
    connection.execute("UPDATE users SET status = 'approved' WHERE id = ?", (info["user_id"],))
    write_audit(connection, staff_id, "register_student", f"user:{info['user_id']}",
                f"{full_name.strip()} ({info['user_code']}) registered and approved")
    connection.commit()
    connection.close()
    return True, f"Registered {full_name.strip()}. Library ID {info['user_code']}.", info


def search_students(query="", db_path=None):
    """Students whose name, Library ID, email or phone contains the query (all students if blank)."""
    like = f"%{(query or '').strip()}%"
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT * FROM users WHERE full_name LIKE ? OR user_code LIKE ? OR email LIKE ? OR phone LIKE ? "
        "ORDER BY full_name COLLATE NOCASE", (like, like, like, like)).fetchall()
    connection.close()
    return rows


def get_user_history(user_id, db_path=None):
    """Everything recorded about one student, newest first: registration, approvals, cards, borrows,
    returns, renewals and fines, with the staff member or 'Kiosk' who did it."""
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT audit_log.timestamp, audit_log.action, audit_log.details, "
        "COALESCE(staff.username, 'Kiosk / self-service') AS by_whom FROM audit_log "
        "LEFT JOIN staff ON staff.id = audit_log.staff_id WHERE audit_log.target = ? "
        "ORDER BY audit_log.id DESC", (f"user:{user_id}",)).fetchall()
    connection.close()
    return rows


def reissue_qr_token(staff_id, user_id, db_path=None):
    """Give a user a new card code, e.g. when a card is lost. The old card stops working at once.
    Returns (success, message, new_token)."""
    token = secrets.token_urlsafe(24)
    connection = get_connection(db_path)
    try:
        updated = connection.execute("UPDATE users SET qr_token = ? WHERE id = ?", (token, user_id)).rowcount
        if updated == 0:
            return False, "User not found.", None
        write_audit(connection, staff_id, "reissue_card", f"user:{user_id}", "old card cancelled")
        connection.commit()
        return True, "New card issued. The old card no longer works.", token
    finally:
        connection.close()


def get_users(db_path=None):
    connection = get_connection(db_path)
    rows = connection.execute("SELECT * FROM users ORDER BY full_name").fetchall()
    connection.close()
    return rows


def get_pending_users(db_path=None):
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT * FROM users WHERE status = 'pending' ORDER BY created_at").fetchall()
    connection.close()
    return rows


def get_user(user_id, db_path=None):
    connection = get_connection(db_path)
    row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    connection.close()
    return row


def get_staff(staff_id=None, username=None, db_path=None):
    """Look staff up by id or by username."""
    connection = get_connection(db_path)
    if staff_id is not None:
        row = connection.execute("SELECT * FROM staff WHERE id = ?", (staff_id,)).fetchone()
    else:
        row = connection.execute("SELECT * FROM staff WHERE username = ?", (username,)).fetchone()
    connection.close()
    return row


def authenticate(login, password, db_path=None):
    """Check a login. Staff sign in with their username; users with their username or user code.
    Returns ('staff', row), ('user', row) or (None, None). A pending or deactivated user can still
    sign in to see their status, but borrow_book refuses them."""
    login = login.strip()
    connection = get_connection(db_path)
    staff = connection.execute("SELECT * FROM staff WHERE username = ?", (login,)).fetchone()
    user = connection.execute(
        "SELECT * FROM users WHERE username = ? OR UPPER(user_code) = UPPER(?)", (login, login)).fetchone()
    connection.close()
    if staff is not None and check_password(password, staff["password_hash"]):
        return "staff", staff
    if user is not None and check_password(password, user["password_hash"]):
        return "user", user
    return None, None


def get_audit_log(db_path=None):
    connection = get_connection(db_path)
    rows = connection.execute(
        "SELECT audit_log.id, audit_log.timestamp, staff.username AS staff, audit_log.action, "
        "audit_log.target, audit_log.details FROM audit_log "
        "LEFT JOIN staff ON staff.id = audit_log.staff_id ORDER BY audit_log.id DESC").fetchall()
    connection.close()
    return rows


if __name__ == "__main__":
    initialize_database()
    print("Library database initialized successfully.")
