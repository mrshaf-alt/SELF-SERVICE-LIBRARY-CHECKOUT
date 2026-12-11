from datetime import datetime, timedelta
import sqlite3
from auth import hash_password

DB_PATH = "test_library.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_mock_db():
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_code TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            approval_status TEXT NOT NULL,
            registered_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS loans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_code TEXT NOT NULL,
            book_id TEXT NOT NULL,
            book_title TEXT NOT NULL,
            borrowed_date TEXT NOT NULL,
            due_date TEXT NOT NULL,
            returned_date TEXT,
            status TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS flagged_checkouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_code TEXT NOT NULL,
            guess_1 TEXT NOT NULL,
            conf_1 REAL NOT NULL,
            guess_2 TEXT NOT NULL,
            conf_2 REAL NOT NULL,
            guess_3 TEXT NOT NULL,
            conf_3 REAL NOT NULL,
            status TEXT NOT NULL,
            confirmed_book TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS fines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_code TEXT NOT NULL,
            book_title TEXT NOT NULL,
            days_overdue INTEGER NOT NULL,
            amount_ngn REAL NOT NULL,
            status TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            note TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            actor_code TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            details TEXT NOT NULL
        )
    """)

    # Seed sample data only on first run
    existing = cur.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
    if existing == 0:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sample_users = [
            ("STAFF01", "Amina Yusuf", "amina@library.edu", "staff", hash_password("staff123"), "approved", now_str),
            ("STU001", "Chinedu Okafor", "chinedu@student.edu", "user", hash_password("user123"), "approved", now_str),
            ("STU002", "Zainab Musa", "zainab@student.edu", "user", hash_password("user123"), "pending", now_str),
        ]
        cur.executemany(
            """
            INSERT INTO users (user_code, full_name, email, role, password_hash, approval_status, registered_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            sample_users,
        )

        # Sample loans: one currently borrowed, one already returned
        cur.executemany(
            """
            INSERT INTO loans (user_code, book_id, book_title, borrowed_date, due_date, returned_date, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("STU001", "BK001", "Introduction to Algorithms", "2026-11-28", "2026-12-12", None, "borrowed"),
                ("STU001", "BK004", "Clean Code", "2026-11-10", "2026-11-24", "2026-11-22", "returned"),
            ],
        )

        # Sample fines: one unpaid, one paid, one waived
        cur.executemany(
            """
            INSERT INTO fines (user_code, book_title, days_overdue, amount_ngn, status, updated_at, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("STU001", "Database System Concepts", 4, 2000.0, "unpaid", now_str, "Overdue return"),
                ("STU001", "Operating System Concepts", 2, 1000.0, "paid", now_str, "Paid by user"),
                ("STU001", "Computer Networks", 1, 0.0, "waived", now_str, "Waived by STAFF01: First offense"),
            ],
        )

        cur.execute(
            """
            INSERT INTO flagged_checkouts
                (user_code, guess_1, conf_1, guess_2, conf_2, guess_3, conf_3, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "STU001",
                "Python Crash Course",
                0.54,
                "Automate the Boring Stuff",
                0.29,
                "Fluent Python",
                0.11,
                "pending_review",
            ),
        )

    conn.commit()
    conn.close()


def log_audit(actor_code: str, action: str, target: str, details: str):
    conn = get_connection()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        """
        INSERT INTO audit_log (timestamp, actor_code, action, target, details)
        VALUES (?, ?, ?, ?, ?)
        """,
        (now_str, actor_code, action, target, details),
    )
    conn.commit()
    conn.close()


def register_new_user(full_name: str, email: str, password: str) -> str:
    conn = get_connection()
    cur = conn.cursor()
    count = cur.execute("SELECT COUNT(*) AS cnt FROM users WHERE role = 'user'").fetchone()["cnt"]
    new_user_code = f"STU{count + 1:03d}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cur.execute(
        """
        INSERT INTO users (user_code, full_name, email, role, password_hash, approval_status, registered_at)
        VALUES (?, ?, ?, 'user', ?, 'pending', ?)
        """,
        (new_user_code, full_name.strip(), email.strip(), hash_password(password), now_str),
    )
    conn.commit()
    conn.close()
    log_audit(new_user_code, "user_registered", new_user_code, f"New registration for {full_name} (Pending approval)")
    return new_user_code


def get_user_by_code(user_code: str):
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM users WHERE UPPER(user_code) = UPPER(?)",
        (user_code.strip(),),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_users():
    conn = get_connection()
    rows = conn.execute(
        "SELECT user_code, full_name, email, role, approval_status, registered_at FROM users ORDER BY id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_pending_users():
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, user_code, full_name, email, approval_status, registered_at FROM users WHERE approval_status = 'pending'"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_user_approval(user_code: str, new_status: str, staff_code: str):
    conn = get_connection()
    conn.execute(
        "UPDATE users SET approval_status = ? WHERE user_code = ?",
        (new_status, user_code),
    )
    conn.commit()
    conn.close()
    log_audit(staff_code, f"user_{new_status}", user_code, f"Set approval_status to {new_status}")


def borrow_book(user_code: str, book_id: str, book_title: str):
    conn = get_connection()
    today = datetime.now()
    borrowed_date = today.strftime("%Y-%m-%d")
    due_date = (today + timedelta(days=14)).strftime("%Y-%m-%d")
    conn.execute(
        """
        INSERT INTO loans (user_code, book_id, book_title, borrowed_date, due_date, returned_date, status)
        VALUES (?, ?, ?, ?, ?, NULL, 'borrowed')
        """,
        (user_code, book_id.strip().upper(), book_title.strip(), borrowed_date, due_date),
    )
    conn.commit()
    conn.close()
    log_audit(user_code, "borrow_book", book_id, f"Borrowed '{book_title}' (Due: {due_date})")


def return_book(loan_id: int, user_code: str):
    conn = get_connection()
    returned_date = datetime.now().strftime("%Y-%m-%d")
    row = conn.execute("SELECT book_title FROM loans WHERE id = ?", (loan_id,)).fetchone()
    title = row["book_title"] if row else "Book"
    conn.execute(
        """
        UPDATE loans
        SET status = 'returned', returned_date = ?
        WHERE id = ?
        """,
        (returned_date, loan_id),
    )
    conn.commit()
    conn.close()
    log_audit(user_code, "return_book", f"loan_{loan_id}", f"Returned '{title}' on {returned_date}")


def get_loans_for_user(user_code: str):
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, book_id, book_title, borrowed_date, due_date, returned_date, status FROM loans WHERE user_code = ? ORDER BY id DESC",
        (user_code,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_all_loans():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM loans ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_fines_for_user(user_code: str):
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, book_title, days_overdue, amount_ngn, status, updated_at, note FROM fines WHERE user_code = ? ORDER BY id DESC",
        (user_code,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_all_fines():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM fines ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_unpaid_fines():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM fines WHERE status = 'unpaid' ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def pay_fine(fine_id: int, user_code: str):
    conn = get_connection()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute("SELECT amount_ngn, book_title FROM fines WHERE id = ?", (fine_id,)).fetchone()
    conn.execute(
        """
        UPDATE fines
        SET status = 'paid', updated_at = ?, note = 'Paid by user'
        WHERE id = ?
        """,
        (now_str, fine_id),
    )
    conn.commit()
    conn.close()
    if row:
        log_audit(user_code, "pay_fine", f"fine_{fine_id}", f"Paid NGN {row['amount_ngn']} for '{row['book_title']}'")


def waive_fine(fine_id: int, reason: str, staff_code: str):
    conn = get_connection()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute("SELECT user_code, amount_ngn FROM fines WHERE id = ?", (fine_id,)).fetchone()
    note = f"Waived by {staff_code}: {reason}"
    conn.execute(
        """
        UPDATE fines
        SET amount_ngn = 0.0, status = 'waived', updated_at = ?, note = ?
        WHERE id = ?
        """,
        (now_str, note, fine_id),
    )
    conn.commit()
    conn.close()
    details = f"Waived NGN {row['amount_ngn']} for {row['user_code']}. Reason: {reason}" if row else reason
    log_audit(staff_code, "waive_fine", f"fine_{fine_id}", details)


def get_flagged_checkouts():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM flagged_checkouts WHERE status = 'pending_review'").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def confirm_flagged_checkout(checkout_id: int, confirmed_book: str, staff_code: str):
    conn = get_connection()
    row = conn.execute("SELECT user_code FROM flagged_checkouts WHERE id = ?", (checkout_id,)).fetchone()
    user_code = row["user_code"] if row else "UNKNOWN"
    conn.execute(
        """
        UPDATE flagged_checkouts
        SET status = 'confirmed', confirmed_book = ?
        WHERE id = ?
        """,
        (confirmed_book, checkout_id),
    )
    conn.commit()
    conn.close()
    log_audit(
        staff_code,
        "confirm_book_match",
        f"checkout_{checkout_id}",
        f"Confirmed '{confirmed_book}' for user {user_code}",
    )


def get_audit_logs():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]
