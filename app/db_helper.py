from datetime import datetime
from pathlib import Path
import sqlite3
import sys

# Ensure backend/ is importable regardless of working directory
ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database as backend_db
import loan_logic as backend_loans


DB_PATH = backend_db.DB_PATH

import pandas as pd
...
DB_PATH = backend_db.DB_PATH
VISION_MATCHES_CSV = ROOT_DIR / "vision" / "book_matches.csv"

def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_integration_tables(conn: sqlite3.Connection):
    """Ensure auxiliary UI tables/columns exist alongside schema.sql."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS flagged_checkouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_code TEXT NOT NULL,
            guess_1 TEXT NOT NULL,
            conf_1 REAL NOT NULL,
            guess_2 TEXT NOT NULL,
            conf_2 REAL NOT NULL,
            guess_3 TEXT NOT NULL,
            conf_3 REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending_review',
            confirmed_book TEXT
        )
    """)
    # Ensure fines table supports payment tracking ('unpaid', 'paid', 'waived')
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(fines)").fetchall()}
    if "paid_at" not in cols:
        conn.execute("ALTER TABLE fines ADD COLUMN paid_at TEXT")

def _sync_vision_catalogue(conn: sqlite3.Connection):
    """Safely add unique matched books/copies from book_matches.csv without altering existing rows."""
    if not VISION_MATCHES_CSV.is_file():
        return

    df = pd.read_csv(VISION_MATCHES_CSV)
    required = {"matched_book_id", "copy_code", "matched_title"}
    if not required.issubset(df.columns):
        return

    unique_rows = df[["matched_book_id", "copy_code", "matched_title", "matched_author", "shelf"]].drop_duplicates(
        subset=["copy_code"]
    )
    for _, r in unique_rows.iterrows():
        book_id = str(r["matched_book_id"]).strip()
        copy_code = str(r["copy_code"]).strip()
        title = str(r["matched_title"]).strip()
        author = str(r.get("matched_author") or "").strip()
        shelf = str(r.get("shelf") or "").strip()
        if not book_id or not copy_code or not title:
            continue

        existing_book = conn.execute("SELECT id FROM books WHERE book_id = ?", (book_id,)).fetchone()
        if existing_book:
            book_pk = existing_book["id"]
        else:
            cur = conn.execute(
                "INSERT INTO books (book_id, title, author, isbn, shelf) VALUES (?, ?, ?, '', ?)",
                (book_id, title, author, shelf),
            )
            book_pk = cur.lastrowid

        conn.execute(
            "INSERT OR IGNORE INTO copies (book_id, copy_code, status) VALUES (?, ?, 'available')",
            (book_pk, copy_code),
        )


def get_vision_matches():
    """Return rows from vision/book_matches.csv for optional UI selection."""
    if not VISION_MATCHES_CSV.is_file():
        return []
    df = pd.read_csv(VISION_MATCHES_CSV)
    return df.to_dict(orient="records")

def init_mock_db():
    """Initialize the real backend library.db from schema.sql and seed starter records if empty."""
    backend_db.initialize_database(DB_PATH)
    conn = get_connection()
    _ensure_integration_tables(conn)

    # Seed starter staff account if none exists
    staff_count = conn.execute("SELECT COUNT(*) AS cnt FROM staff").fetchone()["cnt"]
    if staff_count == 0:
        conn.execute(
            "INSERT INTO staff (username, password_hash, full_name) VALUES (?, ?, ?)",
            ("STAFF01", backend_db.hash_password("staff123"), "Amina Yusuf"),
        )

    # Seed starter student users if none exist
    user_count = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
    if user_count == 0:
        conn.execute(
            """
            INSERT INTO users (user_code, qr_token, username, password_hash, full_name, photo_path, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("STU001", "QR_STU001_DEMO", "chinedu", backend_db.hash_password("user123"), "Chinedu Okafor", "", "approved"),
        )
        conn.execute(
            """
            INSERT INTO users (user_code, qr_token, username, password_hash, full_name, photo_path, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("STU002", "QR_STU002_DEMO", "zainab", backend_db.hash_password("user123"), "Zainab Musa", "", "pending"),
        )

    # Seed starter catalogue books & physical copies if empty
    book_count = conn.execute("SELECT COUNT(*) AS cnt FROM books").fetchone()["cnt"]
    if book_count == 0:
        starter_books = [
            ("BK001", "Introduction to Algorithms", "Thomas H. Cormen", "9780262046305", "A1", "BK001-A"),
            ("BK002", "Clean Code", "Robert C. Martin", "9780132350884", "A2", "BK002-A"),
            ("BK003", "Database System Concepts", "Abraham Silberschatz", "9780078022159", "B1", "BK003-A"),
            ("BK004", "Python Crash Course", "Eric Matthes", "9781593279288", "C1", "BK004-A"),
        ]
        for book_id, title, author, isbn, shelf, copy_code in starter_books:
            cur = conn.execute(
                "INSERT INTO books (book_id, title, author, isbn, shelf) VALUES (?, ?, ?, ?, ?)",
                (book_id, title, author, isbn, shelf),
            )
            conn.execute(
                "INSERT INTO copies (book_id, copy_code, status) VALUES (?, ?, 'available')",
                (cur.lastrowid, copy_code),
            )

    # Seed one sample flagged checkout for staff review if empty
    flagged_count = conn.execute("SELECT COUNT(*) AS cnt FROM flagged_checkouts").fetchone()["cnt"]
    if flagged_count == 0:
        conn.execute(
            """
            INSERT INTO flagged_checkouts
                (user_code, guess_1, conf_1, guess_2, conf_2, guess_3, conf_3, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending_review')
            """,
            ("STU001", "Python Crash Course", 0.54, "Clean Code", 0.29, "Introduction to Algorithms", 0.11),
        )

    _sync_vision_catalogue(conn)
    conn.commit()
    conn.close()


def _resolve_staff_id(conn: sqlite3.Connection, staff_code: str):
    row = conn.execute(
        "SELECT id FROM staff WHERE UPPER(username) = UPPER(?)",
        (staff_code.strip(),),
    ).fetchone()
    return row["id"] if row else None


def log_audit(actor_code: str, action: str, target: str, details: str):
    conn = get_connection()
    staff_id = _resolve_staff_id(conn, actor_code)
    backend_db.write_audit(conn, staff_id, action, target, f"[{actor_code}] {details}")
    conn.commit()
    conn.close()


def save_passport_photo(uploaded_file) -> str:
    """Save an uploaded passport photo to app/uploads/photos and return its path."""
    if uploaded_file is None:
        return ""
    photos_dir = Path(__file__).resolve().parent / "uploads" / "photos"
    photos_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{Path(uploaded_file.name).name}"
    target_path = photos_dir / safe_name
    target_path.write_bytes(uploaded_file.getbuffer())
    return str(target_path)


def register_new_user(
    full_name: str,
    email: str,
    password: str,
    phone: str = "",
    photo_path: str = "",
) -> str:
    base_username = email.strip().split("@")[0] if "@" in email else email.strip()
    ok, msg, data = backend_db.register_user(
        username=base_username,
        password=password,
        full_name=full_name.strip(),
        photo_path=photo_path,
        db_path=DB_PATH,
    )
    if not ok:
        fallback_username = f"{base_username}_{datetime.now().strftime('%H%M%S')}"
        ok, msg, data = backend_db.register_user(
            username=fallback_username,
            password=password,
            full_name=full_name.strip(),
            photo_path=photo_path,
            db_path=DB_PATH,
        )
    if not ok or not data:
        raise ValueError(msg)

    new_user_code = data["user_code"]
    extra = []
    if phone.strip():
        extra.append(f"phone={phone.strip()}")
    if photo_path:
        extra.append(f"photo={photo_path}")
    suffix = f" ({', '.join(extra)})" if extra else ""
    log_audit(
        new_user_code,
        "user_registered",
        new_user_code,
        f"New registration for {full_name} ({email}){suffix}",
    )
    return new_user_code

def _row_get(row, key: str, default=""):
    if row is None:
        return default
    try:
        val = row[key]
        return default if val is None else val
    except (IndexError, KeyError):
        return default

def get_user_by_code(user_code: str):
    code = user_code.strip()
    conn = get_connection()

    # Check staff table first
    staff = conn.execute(
        "SELECT * FROM staff WHERE UPPER(username) = UPPER(?)",
        (code,),
    ).fetchone()
    if staff:
        conn.close()
        return {
            "id": _row_get(staff, "id"),
            "user_code": _row_get(staff, "username"),
            "full_name": _row_get(staff, "full_name") or _row_get(staff, "username"),
            "email": f"{str(_row_get(staff, 'username')).lower()}@library.edu",
            "role": "staff",
            "password_hash": _row_get(staff, "password_hash"),
            "approval_status": "approved",
            "registered_at": _row_get(staff, "created_at", ""),
        }

    # Check users table (by user_code or username)
    user = conn.execute(
        "SELECT * FROM users WHERE UPPER(user_code) = UPPER(?) OR UPPER(username) = UPPER(?)",
        (code, code),
    ).fetchone()
    conn.close()
    if not user:
        return None

    return {
        "id": _row_get(user, "id"),
        "user_code": _row_get(user, "user_code"),
        "qr_token": _row_get(user, "qr_token"),
        "full_name": _row_get(user, "full_name") or _row_get(user, "username"),
        "email": _row_get(user, "username"),
        "role": "user",
        "password_hash": _row_get(user, "password_hash"),
        "approval_status": _row_get(user, "status", "pending"),
        "registered_at": _row_get(user, "created_at", ""),
    }


def get_all_users():
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT user_code, full_name, username AS email, 'user' AS role,
               status AS approval_status, created_at AS registered_at
        FROM users
        ORDER BY id DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_pending_users():
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT id, user_code, full_name, username AS email,
               status AS approval_status, created_at AS registered_at
        FROM users
        WHERE status = 'pending'
        ORDER BY id DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_user_approval(user_code: str, new_status: str, staff_code: str):
    # Map UI 'rejected' to backend schema's 'deactivated'
    mapped_status = "deactivated" if new_status == "rejected" else new_status
    conn = get_connection()
    user = conn.execute("SELECT id FROM users WHERE user_code = ?", (user_code,)).fetchone()
    staff_id = _resolve_staff_id(conn, staff_code)
    conn.close()

    if user:
        backend_db.set_user_status(staff_id, user["id"], mapped_status, db_path=DB_PATH)


def borrow_book(user_code: str, book_id: str, book_title: str = ""):
    """Bridge UI borrow action to backend/loan_logic.py using copy_code (e.g., BK001-A or BK001)."""
    conn = get_connection()
    user = conn.execute("SELECT id FROM users WHERE UPPER(user_code) = UPPER(?)", (user_code.strip(),)).fetchone()
    if not user:
        conn.close()
        raise ValueError("User not found.")

    code = book_id.strip().upper()
    # Accept either exact copy_code (BK001-A) or book_id (BK001 -> first available copy)
    copy = conn.execute("SELECT copy_code FROM copies WHERE UPPER(copy_code) = ?", (code,)).fetchone()
    if not copy:
        copy = conn.execute(
            """
            SELECT copies.copy_code
            FROM copies
            JOIN books ON books.id = copies.book_id
            WHERE UPPER(books.book_id) = ? AND copies.status = 'available'
            LIMIT 1
            """,
            (code,),
        ).fetchone()
    conn.close()

    if not copy:
        raise ValueError(f"No available copy found for '{code}'. Try a valid copy code like BK001-A.")

    ok, msg, _due = backend_loans.borrow_book(user["id"], copy["copy_code"], db_path=DB_PATH)
    if not ok:
        raise ValueError(msg)
    log_audit(user_code, "borrow_book", copy["copy_code"], msg)


def return_book(loan_id: int, user_code: str):
    """Close open loan via backend/loan_logic.py so overdue fines calculate automatically."""
    conn = get_connection()
    row = conn.execute(
        """
        SELECT copies.copy_code, books.title
        FROM loans
        JOIN copies ON copies.id = loans.copy_id
        JOIN books ON books.id = copies.book_id
        WHERE loans.id = ?
        """,
        (loan_id,),
    ).fetchone()
    conn.close()

    if not row:
        raise ValueError("Loan record not found.")

    ok, msg, _fine = backend_loans.return_book(row["copy_code"], db_path=DB_PATH)
    if not ok:
        raise ValueError(msg)
    log_audit(user_code, "return_book", row["copy_code"], f"Returned '{row['title']}': {msg}")


def get_loans_for_user(user_code: str):
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT loans.id,
               copies.copy_code AS book_id,
               books.title AS book_title,
               loans.loan_date AS borrowed_date,
               loans.due_date,
               loans.return_date AS returned_date,
               CASE WHEN loans.return_date IS NULL THEN 'borrowed' ELSE 'returned' END AS status
        FROM loans
        JOIN users ON users.id = loans.user_id
        JOIN copies ON copies.id = loans.copy_id
        JOIN books ON books.id = copies.book_id
        WHERE UPPER(users.user_code) = UPPER(?)
        ORDER BY loans.id DESC
        """,
        (user_code.strip(),),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_all_loans():
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT loans.id,
               users.user_code,
               copies.copy_code AS book_id,
               books.title AS book_title,
               loans.loan_date AS borrowed_date,
               loans.due_date,
               loans.return_date AS returned_date,
               CASE WHEN loans.return_date IS NULL THEN 'borrowed' ELSE 'returned' END AS status
        FROM loans
        JOIN users ON users.id = loans.user_id
        JOIN copies ON copies.id = loans.copy_id
        JOIN books ON books.id = copies.book_id
        ORDER BY loans.id DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_fines_for_user(user_code: str):
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT fines.id,
               books.title AS book_title,
               fines.days_overdue,
               fines.amount AS amount_ngn,
               fines.status,
               COALESCE(fines.paid_at, loans.return_date, '') AS updated_at,
               COALESCE(fines.waive_reason, 'Overdue fine') AS note
        FROM fines
        JOIN loans ON loans.id = fines.loan_id
        JOIN users ON users.id = loans.user_id
        JOIN copies ON copies.id = loans.copy_id
        JOIN books ON books.id = copies.book_id
        WHERE UPPER(users.user_code) = UPPER(?)
        ORDER BY fines.id DESC
        """,
        (user_code.strip(),),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_all_fines():
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT fines.id,
               users.user_code,
               books.title AS book_title,
               fines.days_overdue,
               fines.amount AS amount_ngn,
               fines.status,
               COALESCE(fines.paid_at, loans.return_date, '') AS updated_at,
               COALESCE(fines.waive_reason, '') AS note
        FROM fines
        JOIN loans ON loans.id = fines.loan_id
        JOIN users ON users.id = loans.user_id
        JOIN copies ON copies.id = loans.copy_id
        JOIN books ON books.id = copies.book_id
        ORDER BY fines.id DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_unpaid_fines():
    return [f for f in get_all_fines() if f["status"] == "unpaid"]


def pay_fine(fine_id: int, user_code: str):
    conn = get_connection()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute("SELECT amount FROM fines WHERE id = ?", (fine_id,)).fetchone()
    conn.execute(
        "UPDATE fines SET status = 'paid', paid_at = ? WHERE id = ?",
        (now_str, fine_id),
    )
    conn.commit()
    conn.close()
    if row:
        log_audit(user_code, "pay_fine", f"fine:{fine_id}", f"Paid NGN {row['amount']}")


def waive_fine(fine_id: int, reason: str, staff_code: str):
    conn = get_connection()
    staff_id = _resolve_staff_id(conn, staff_code)
    conn.close()
    ok, msg = backend_loans.waive_fine(staff_id, fine_id, reason, db_path=DB_PATH)
    if not ok:
        raise ValueError(msg)


def get_flagged_checkouts():
    conn = get_connection()
    _ensure_integration_tables(conn)
    rows = conn.execute("SELECT * FROM flagged_checkouts WHERE status = 'pending_review'").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def confirm_flagged_checkout(checkout_id: int, confirmed_book: str, staff_code: str):
    conn = get_connection()
    _ensure_integration_tables(conn)
    row = conn.execute("SELECT user_code FROM flagged_checkouts WHERE id = ?", (checkout_id,)).fetchone()
    user_code = row["user_code"] if row else "UNKNOWN"
    conn.execute(
        "UPDATE flagged_checkouts SET status = 'confirmed', confirmed_book = ? WHERE id = ?",
        (confirmed_book, checkout_id),
    )
    conn.commit()
    conn.close()
    log_audit(
        staff_code,
        "confirm_book_match",
        f"checkout:{checkout_id}",
        f"Confirmed '{confirmed_book}' for user {user_code}",
    )

def get_audit_logs():
    conn = get_connection()
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(audit_log)").fetchall()}

    ts_col = None
    for candidate in ("created_at", "timestamp", "logged_at", "time"):
        if candidate in cols:
            ts_col = candidate
            break

    ts_expr = f"audit_log.{ts_col} AS timestamp" if ts_col else "'' AS timestamp"
    order_by = f"audit_log.{ts_col} DESC, audit_log.id DESC" if ts_col else "audit_log.id DESC"

    rows = conn.execute(
        f"""
        SELECT audit_log.id,
               {ts_expr},
               COALESCE(staff.username, 'SYSTEM') AS actor_code,
               audit_log.action,
               COALESCE(audit_log.target, '') AS target,
               COALESCE(audit_log.details, '') AS details
        FROM audit_log
        LEFT JOIN staff ON staff.id = audit_log.staff_id
        ORDER BY {order_by}
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]