"""Unified Self-Service Library application (Kiosk + Staff Dashboard in one tab).

Run from the repo root:
    streamlit run app/main_app.py

Top navigation lets you switch cleanly between:
- Self-Service Kiosk (default): students scan their QR card and borrow books.
- Staff Dashboard: staff sign in to verify returns, manage loans/fines, review flagged
  checkouts, register students, and add/remove catalogue books.
"""
import streamlit as st
from db_helper import authenticate, init_db, refresh_session
from kiosk import render_kiosk
from staff_dashboard import render_staff_dashboard
from ui_theme import apply_student_theme, hero_header

st.set_page_config(page_title="Self-Service Library", page_icon="📚", layout="wide")
init_db()


def _kiosk_page():
    render_kiosk()


def _staff_page():
    apply_student_theme()
    st.session_state.setdefault("user", None)

    if st.session_state.user is None:
        hero_header(
            "📚 Self-Service Library — Staff Sign-in",
            "Register students, issue library ID cards, verify returns, and manage loans and catalogue",
        )
        st.info(
            "Demo login — Staff: `STAFF01` / `staff123`. Students do not sign in here: "
            "they use their library ID card on the Self-Service Kiosk tab."
        )
        with st.form("login_form"):
            login = st.text_input("Staff username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in")
        if submitted:
            person = authenticate(login, password)
            if person and person["role"] == "staff":
                st.session_state.user = person
                st.rerun()
            elif person:
                st.error(
                    "This page is for library staff. Students borrow books on the Self-Service Kiosk tab "
                    "with their library ID card."
                )
            else:
                st.error("Invalid staff username or password.")
        return

    current_user = refresh_session(st.session_state.user)
    if current_user is None or current_user["role"] != "staff":
        st.session_state.user = None
        st.rerun()
    st.session_state.user = current_user

    with st.sidebar:
        st.markdown("### 🧑‍💼 Library Staff")
        st.write(f"**Name:** {current_user['full_name']}")
        st.write(f"**Username:** `{current_user['user_code']}`")
        st.markdown("---")
        if st.button("Sign out"):
            st.session_state.user = None
            st.rerun()

    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))

    render_staff_dashboard(current_user)


pages = [
    st.Page(_kiosk_page, title="Self-Service Kiosk", icon="📚", url_path="kiosk", default=True),
    st.Page(_staff_page, title="Staff Dashboard", icon="🧑‍💼", url_path="staff"),
]
st.navigation(pages, position="top").run()
