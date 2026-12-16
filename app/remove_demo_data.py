"""Remove the demo data before the library uses the app for real. Run once, from the repo root, with the
app stopped:

    python app/remove_demo_data.py

What it does (after showing you and asking you to type y):
  * Demo Student One and Demo Student Two (stu001/stu002@example.com) are deleted with their loans,
    fines, uncertain-match reviews, history lines and silhouette photos. Books they had are put back on the shelf.
  * The demo staff account STAFF01 is switched off: its password is replaced with a random one nobody
    knows, so it can no longer sign in. It is kept (not deleted) so the history of anything done while
    signed in as STAFF01, such as registering real students, stays readable.

It refuses to run unless at least one other staff account exists, so you can still sign in afterwards.
Real students, real loans, the catalogue and the settings are not touched.
"""
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db_helper import db  # noqa: E402

DEMO_EMAILS = ("stu001@example.com", "stu002@example.com")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    db.initialize_database()
    connection = db.get_connection()
    try:
        staff = connection.execute("SELECT id, username, full_name FROM staff").fetchall()
        others = [s for s in staff if s["username"].upper() != "STAFF01"]
        demo_staff = next((s for s in staff if s["username"].upper() == "STAFF01"), None)
        if not others:
            print("No other staff account exists yet. Add yourself under Staff Accounts first, then run this again.")
            return 1
        students = connection.execute(
            f"SELECT id, full_name, user_code, photo_path FROM users WHERE LOWER(email) IN "
            f"({','.join('?' * len(DEMO_EMAILS))})", DEMO_EMAILS).fetchall()

        print("This will:")
        for s in students:
            print(f"  - delete demo student {s['full_name']} ({s['user_code']}) and their loans, fines and history")
        if demo_staff is not None:
            print("  - switch off the demo staff sign-in STAFF01 (it will no longer work)")
        print(f"Staff who can still sign in: {', '.join(s['username'] for s in others)}")
        if not students and demo_staff is None:
            print("Nothing to remove: the demo data is already gone.")
            return 0
        if "--yes" not in argv and input("Type y to continue: ").strip().lower() != "y":
            print("Nothing changed.")
            return 0

        for s in students:
            uid = s["id"]
            connection.execute(
                "UPDATE copies SET status = 'available' WHERE id IN "
                "(SELECT copy_id FROM loans WHERE user_id = ? AND return_date IS NULL)", (uid,))
            connection.execute("DELETE FROM fines WHERE loan_id IN (SELECT id FROM loans WHERE user_id = ?)", (uid,))
            connection.execute("DELETE FROM loans WHERE user_id = ?", (uid,))
            connection.execute("DELETE FROM flagged_checkouts WHERE user_id = ?", (uid,))
            connection.execute("DELETE FROM audit_log WHERE target = ?", (f"user:{uid}",))
            connection.execute("DELETE FROM users WHERE id = ?", (uid,))
            photo = db.photo_file(s["photo_path"]) if s["photo_path"] else None
            if photo and Path(photo).is_file():
                Path(photo).unlink()
        if demo_staff is not None:
            connection.execute(
                "UPDATE staff SET password_hash = ?, full_name = ? WHERE id = ?",
                (db.hash_password(secrets.token_urlsafe(24)), "Demo Staff (switched off)", demo_staff["id"]))
            db.write_audit(connection, None, "demo_removed", "staff:STAFF01",
                           "Demo students deleted and demo staff sign-in switched off")
        connection.commit()
        print("Done. Demo data removed. Start the app and sign in with your own staff account.")
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
