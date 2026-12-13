"""Email reminders for books due or overdue.

The Gmail settings come from environment variables on the computer running the app, never from
the code, so the app password is never uploaded to GitHub. See README.md, "Email reminders".
    SMTP_HOST=smtp.gmail.com   SMTP_PORT=465   SMTP_SENDER=<library gmail>   SMTP_APP_PASSWORD=<16-letter app password>
"""
from email.message import EmailMessage
import os
import smtplib


def is_email_configured() -> bool:
    return bool(
        os.getenv("SMTP_HOST", "").strip()
        and os.getenv("SMTP_SENDER", "").strip()
        and os.getenv("SMTP_APP_PASSWORD", "").strip()
    )


def send_email(to_email: str, subject: str, body: str) -> tuple[bool, str]:
    """Send a plain-text email via SMTP (supports SSL on 465 and STARTTLS on 587)."""
    recipient = (to_email or "").strip()
    if not recipient or "@" not in recipient:
        return False, "Missing or invalid recipient email address."

    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
    sender = os.getenv("SMTP_SENDER", "").strip()
    password = os.getenv("SMTP_APP_PASSWORD", "").strip()

    if not host or not sender or not password:
        return False, "SMTP settings not configured (SMTP_HOST, SMTP_SENDER, SMTP_APP_PASSWORD)."

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=25) as server:
                server.login(sender, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=25) as server:
                server.starttls()
                server.login(sender, password)
                server.send_message(msg)
        return True, f"Sent to {recipient}"
    except Exception as exc:
        return False, f"Failed to send to {recipient}: {exc}"


def build_loan_reminder_message(
    student_name: str,
    book_title: str,
    copy_code: str,
    due_date: str,
    days_overdue: int = 0,
    fine_ngn: float = 0.0,
) -> tuple[str, str]:
    if days_overdue > 0:
        subject = f"Overdue Book Reminder: {book_title} ({copy_code})"
        body = (
            f"Hello {student_name},\n\n"
            f"Your borrowed library book '{book_title}' (Copy: {copy_code}) was due on {due_date} "
            f"and is now {days_overdue} day(s) overdue.\n"
            f"Fine so far: NGN {fine_ngn:,.2f} (it keeps growing until the book is returned).\n\n"
            f"Please return the book as soon as possible. Any fine can be paid at the library desk.\n\n"
            f"— Self-Service Library System"
        )
    else:
        subject = f"Book Return Reminder: {book_title} ({copy_code})"
        body = (
            f"Hello {student_name},\n\n"
            f"This is a friendly reminder regarding your borrowed book '{book_title}' "
            f"(Copy: {copy_code}), due on {due_date}.\n\n"
            f"Please return it on or before the due date to avoid overdue fines.\n\n"
            f"— Self-Service Library System"
        )
    return subject, body