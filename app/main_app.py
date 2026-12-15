"""Library staff application. Staff sign in here to register students, issue library ID cards,
manage loans, returns and fines, review uncertain camera matches and change the library's rules.

Students do not sign in or register here: staff register them, and they borrow and return at the
self-service kiosk with their library ID card. The kiosk is the second page of this app (top menu), so
one command starts both:

    streamlit run app/main_app.py

The kiosk can still be run on its own on a separate kiosk computer: streamlit run app/kiosk.py
"""
from pathlib import Path

import streamlit as st
from db_helper import authenticate, init_db, refresh_session
from staff_dashboard import render_staff_dashboard
from ui_theme import apply_student_theme, hero_header

st.set_page_config(page_title="Self-Service Library", page_icon="📚", layout="wide")
apply_student_theme()
init_db()


def staff_page():
    st.session_state.setdefault("user", None)

    if st.session_state.user is None:
        hero_header("📚 Self-Service Library — Staff Sign-in",
                    "Register students, issue library ID cards, and manage loans, returns and fines")
        st.info("Demo login — Staff: `STAFF01` / `staff123`. Students do not sign in here: they use their "
                "library ID card at the checkout kiosk.")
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
                st.error("This page is for library staff. Students borrow and return books at the kiosk with "
                         "their library ID card.")
            else:
                st.error("Invalid staff username or password.")
        st.stop()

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


APP_DIR = Path(__file__).resolve().parent
pages = [st.Page(staff_page, title="Staff Dashboard", icon="🧑‍💼", url_path="staff", default=True),
         st.Page(str(APP_DIR / "kiosk.py"), title="Self-Service Kiosk", icon="📚", url_path="kiosk")]
st.navigation(pages, position="top").run()
