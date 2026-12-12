import streamlit as st


def apply_student_theme():
    st.markdown(
        """
        <style>
        /* Sidebar: deep navy with crisp white text in both modes */
        section[data-testid="stSidebar"] {
            background: linear-gradient(180deg, #172554 0%, #1e3a8a 100%);
        }
        section[data-testid="stSidebar"] * {
            color: #f8fafc !important;
        }
        section[data-testid="stSidebar"] code {
            background-color: rgba(255, 255, 255, 0.16) !important;
            color: #fde68a !important;
        }
        section[data-testid="stSidebar"] .stButton > button {
            background-color: #f59e0b !important;
            color: #0f172a !important;
            font-weight: 700;
            border: none;
            border-radius: 10px;
            width: 100%;
        }

        /* Hero Banner: high-contrast gradient with bright white text */
        .hero-banner {
            background: linear-gradient(90deg, #1d4ed8 0%, #6d28d9 55%, #be185d 100%);
            padding: 22px 26px;
            border-radius: 16px;
            color: #ffffff !important;
            margin-bottom: 18px;
            border: 1px solid rgba(255, 255, 255, 0.18);
        }
        .hero-banner h1 {
            color: #ffffff !important;
            margin: 0 0 6px 0;
            font-size: 1.9rem;
        }
        .hero-banner p {
            color: #f1f5f9 !important;
            margin: 0;
            font-size: 1rem;
        }

        /* Stat Cards: adapts cleanly to light or dark mode */
        .stat-card {
            background-color: rgba(148, 163, 184, 0.14);
            padding: 15px 18px;
            border-radius: 14px;
            border: 1px solid rgba(148, 163, 184, 0.3);
            border-left: 6px solid #3b82f6;
            margin-bottom: 12px;
        }
        .stat-card.green { border-left-color: #10b981; }
        .stat-card.amber { border-left-color: #f59e0b; }
        .stat-card.purple { border-left-color: #8b5cf6; }
        .stat-card.pink { border-left-color: #ec4899; }

        .stat-label {
            font-size: 0.8rem;
            font-weight: 700;
            opacity: 0.85;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }
        .stat-value {
            font-size: 1.6rem;
            font-weight: 800;
            margin-top: 4px;
        }

        /* Item Cards: translucent surface so native light/dark text stays legible */
        .item-card {
            background-color: rgba(148, 163, 184, 0.12);
            padding: 14px 18px;
            border-radius: 12px;
            border: 1px solid rgba(148, 163, 184, 0.28);
            margin-bottom: 10px;
        }

        /* Status Pills: fixed background + matched high-contrast text */
        .badge {
            display: inline-block;
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 0.75rem;
            font-weight: 700;
            letter-spacing: 0.4px;
        }
        .badge-approved, .badge-paid, .badge-returned {
            background-color: #16a34a;
            color: #ffffff !important;
        }
        .badge-pending, .badge-borrowed, .badge-waived {
            background-color: #d97706;
            color: #ffffff !important;
        }
        .badge-unpaid, .badge-rejected, .badge-deactivated {
            background-color: #dc2626;
            color: #ffffff !important;
        }

        /* Action Buttons */
        .stButton > button, .stFormSubmitButton > button {
            background: linear-gradient(90deg, #2563eb 0%, #4f46e5 100%);
            color: #ffffff !important;
            font-weight: 600;
            border-radius: 10px;
            border: none;
            padding: 0.45rem 1.1rem;
        }
        .stButton > button *, .stFormSubmitButton > button * {
            color: #ffffff !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def hero_header(title: str, subtitle: str):
    st.markdown(
        f"""
        <div class="hero-banner">
            <h1>{title}</h1>
            <p>{subtitle}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def stat_card(label: str, value: str, color: str = "blue"):
    st.markdown(
        f"""
        <div class="stat-card {color}">
            <div class="stat-label">{label}</div>
            <div class="stat-value">{value}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def status_badge(status: str) -> str:
    clean = status.lower().strip()
    return f'<span class="badge badge-{clean}">{status.upper()}</span>'