"""Streamlit front-end shell for the reinsurance business plan model.

Run with:  streamlit run app.py

One file per page:
    page_batch_admin.py        Page 1 — Batch Administration
    page_business_plan.py      Page 2 — Business Plan
    page_data_management.py    Page 3 — Data Management
    page_underwriting_year.py  Page 4 — Underwriting Year
    page_financial_year.py     Page 5 — Financial Year
"""
from __future__ import annotations

import streamlit as st

import db
import ui_common
from page_batch_admin import render as render_batch_admin
from page_business_plan import render as render_business_plan
from page_data_management import render as render_data_management
from page_financial_year import render as render_financial_year
from page_underwriting_year import render as render_underwriting_year

st.set_page_config(
    page_title="Reinsurance Business Plan",
    page_icon=":material/insights:",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource(show_spinner="Connecting to demo_youtube ...")
def bootstrap_database() -> bool:
    """Create DWD tables / ADS views if missing (idempotent) once per process."""
    db.init_schema()
    return True


def main() -> None:
    ui_common.inject_css()
    try:
        bootstrap_database()
    except Exception as exc:  # noqa: BLE001 - show a friendly startup error
        st.error(f"Could not connect to or initialise the database: {exc}")
        st.caption(
            "Check the .env file (DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME) and that "
            "the MySQL database is reachable."
        )
        st.stop()

    # Register navigation first so the menu sits at the top of the sidebar;
    # the page itself runs after the global filters have been rendered.
    pages = [
        st.Page(
            render_batch_admin,
            title="Batch Administration",
            icon=":material/database:",
            url_path="batch-administration",
            default=True,
        ),
        st.Page(
            render_business_plan,
            title="Business Plan",
            icon=":material/edit_note:",
            url_path="business-plan",
        ),
        st.Page(
            render_data_management,
            title="Data Management",
            icon=":material/upload_file:",
            url_path="data-management",
        ),
        st.Page(
            render_underwriting_year,
            title="Underwriting Year",
            icon=":material/calendar_view_month:",
            url_path="underwriting-year",
        ),
        st.Page(
            render_financial_year,
            title="Financial Year",
            icon=":material/calendar_month:",
            url_path="financial-year",
        ),
    ]
    current_page = st.navigation(pages, position="sidebar")

    # Global sidebar filters (Region, LOB, TYPE, NATURE); empty = All.
    st.session_state["filters"] = ui_common.render_sidebar_filters()
    with st.sidebar:
        st.divider()
        st.caption("ODS inputs → Python engine → DWD results → ADS views → Streamlit")

    current_page.run()


if __name__ == "__main__":
    main()
