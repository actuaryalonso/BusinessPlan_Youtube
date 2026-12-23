"""Streamlit front-end shell.

Run with::

    streamlit run app.py

The shell initialises the database, renders the sidebar (navigation + global
LOB filters) and dispatches to the page module selected in the sidebar.
"""
from __future__ import annotations

import importlib

import streamlit as st

st.set_page_config(
    page_title="Reinsurance Business Plan",
    page_icon="📘",
    layout="wide",
    initial_sidebar_state="expanded",
)

import config  # noqa: E402
import db  # noqa: E402
import services  # noqa: E402
import ui_common as ui  # noqa: E402


@st.cache_resource(show_spinner=False)
def bootstrap() -> bool:
    """Create schema objects if missing and seed Batch A / Batch B once."""
    db.ensure_database()
    services.seed_demo_if_needed()
    return True


def main() -> None:
    ui.inject_css()
    try:
        bootstrap()
    except Exception as exc:
        st.error(
            "Could not start the application because the database is not ready:\n\n"
            + db.sanitize_error(exc)
            + "\n\nCheck the DB_* values in `.env` and network access, then reload."
        )
        st.stop()

    page_key, filters = ui.render_sidebar()
    ui.show_flash()

    page = config.PAGE_BY_KEY[page_key]
    try:
        module = importlib.import_module(page["module"])
        module.render(filters)
    except Exception as exc:
        st.error(f"The {page['label']} page could not be rendered: " + db.sanitize_error(exc))
        st.caption("Check the database connection and reload. Technical detail is shown below.")
        st.code(f"{type(exc).__name__}: {db.sanitize_error(exc)}", language="text")


main()
