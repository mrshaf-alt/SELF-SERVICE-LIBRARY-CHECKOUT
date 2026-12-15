-- Group 5 Self-Service Library Checkout: database schema (SQLite)
-- Single source of truth. database.py runs this file; do not create tables anywhere else.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_code     TEXT UNIQUE NOT NULL,          -- short code printed on the card
    qr_token      TEXT UNIQUE NOT NULL,          -- long random string inside the QR
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name     TEXT,
    email         TEXT,                          -- required at registration (checked in database.py)
    phone         TEXT,                          -- required at registration
    address       TEXT,                          -- required at registration
    photo_path    TEXT,                          -- passport photo file name in backend/photos (required at registration)
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','approved','deactivated')),
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- one account per email address (older rows without an email are allowed)
CREATE UNIQUE INDEX IF NOT EXISTS users_email_unique ON users (LOWER(email)) WHERE email IS NOT NULL;

CREATE TABLE IF NOT EXISTS staff (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name     TEXT,
    email         TEXT,
    department    TEXT
);

CREATE TABLE IF NOT EXISTS books (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT UNIQUE,                         -- catalogue ID, e.g. BK001
    isbn    TEXT,
    title   TEXT NOT NULL,
    author  TEXT,
    edition TEXT,                                -- e.g. Third Edition (blank if none)
    shelf   TEXT
);

-- one row per physical copy; each copy has its own sticker/barcode
CREATE TABLE IF NOT EXISTS copies (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id   INTEGER NOT NULL REFERENCES books(id),
    copy_code TEXT UNIQUE NOT NULL,              -- e.g. BK001-A
    status    TEXT NOT NULL DEFAULT 'available'
              CHECK (status IN ('available','on_loan','lost'))
);

CREATE TABLE IF NOT EXISTS loans (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    copy_id     INTEGER NOT NULL REFERENCES copies(id),
    loan_date   TEXT NOT NULL,
    due_date    TEXT NOT NULL,
    return_date TEXT,
    renewals    INTEGER NOT NULL DEFAULT 0,
    confirmed_by_staff INTEGER REFERENCES staff(id)  -- set when a low-confidence match was reviewed
);

CREATE TABLE IF NOT EXISTS fines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    loan_id      INTEGER NOT NULL REFERENCES loans(id),
    days_overdue INTEGER NOT NULL,
    amount       REAL NOT NULL,
    status       TEXT NOT NULL DEFAULT 'unpaid'
                 CHECK (status IN ('unpaid','paid','waived')),
    waived_by    INTEGER REFERENCES staff(id),
    waive_reason TEXT
);

-- low-confidence book matches from the vision system, waiting for staff review
-- guesses are copy codes (e.g. BK001-A) with confidence between 0 and 1
CREATE TABLE IF NOT EXISTS flagged_checkouts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             INTEGER NOT NULL REFERENCES users(id),
    guess_1             TEXT NOT NULL,
    conf_1              REAL NOT NULL,
    guess_2             TEXT,
    conf_2              REAL,
    guess_3             TEXT,
    conf_3              REAL,
    image_path          TEXT,                        -- saved crop of the book, if any
    status              TEXT NOT NULL DEFAULT 'pending_review'
                        CHECK (status IN ('pending_review','confirmed','rejected')),
    confirmed_copy_code TEXT,
    reviewed_by         INTEGER REFERENCES staff(id),
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- staff can change these without touching code
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_id  INTEGER REFERENCES staff(id),
    action    TEXT NOT NULL,                     -- approve_user, deactivate_card, waive_fine, ...
    target    TEXT,
    details   TEXT,
    timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- placeholder defaults: confirm real values with the library
INSERT OR IGNORE INTO settings (key, value) VALUES
    ('loan_days', '14'),
    ('fine_per_day', '100'),
    ('grace_days', '1'),
    ('max_fine', '2000'),
    ('max_renewals', '2'),
    ('max_loans', '5'),                          -- books one student may hold at once
    ('match_threshold', '0.70');                  -- vision confidence needed to log a loan without review
