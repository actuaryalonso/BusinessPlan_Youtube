"""Streamlit front end shell for the reinsurance business plan model.

Architecture: ODS (MySQL inputs) -> Python engine (main.py / lob.py) ->
DWD (MySQL outputs) -> ADS views (sql/schema.sql) -> this app.

app.py is the shell: page configuration, shared CSS, sidebar navigation,
portfolio filters, database bootstrap and dispatch. Batch A / Batch B
selectors are not in the sidebar; they are rendered at the top of the
comparison pages (pages 2, 4 and 5) by ui_common.render_batch_selectors.
Each page lives in its own module:

    page_batch_admin.py        Page 1 - Batch Administration
    page_business_plan.py      Page 2 - Business Plan
    page_data_management.py    Page 3 - Data Management
    page_underwriting_year.py  Page 4 - Underwriting Year
    page_financial_year.py     Page 5 - Financial Year
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import config
import page_batch_admin
import page_business_plan
import page_data_management
import page_financial_year
import page_underwriting_year
from db import ensure_schema
from ui_common import (
    clear_filters,
    load_batches,
    load_dimensions,
    show_flash,
    sync_multi,
)

st.set_page_config(
    page_title=config.APP_TITLE,
    page_icon=config.APP_ICON,
    layout="wide",
    initial_sidebar_state="expanded",
)

PAGE_ADMIN, PAGE_PLAN, PAGE_DATA, PAGE_UY, PAGE_FY = config.PAGES

APP_CSS = """
<style>
.block-container {padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1500px;}
.bp-hero {
    background: linear-gradient(120deg, #12304f 0%, #1f4f78 100%);
    border-radius: 16px; padding: 1.35rem 1.6rem 1.3rem 1.6rem; color: #fff;
    margin-bottom: 1.05rem; box-shadow: 0 8px 22px rgba(18,48,79,.16);
}
.bp-hero .kicker {font-size: .72rem; letter-spacing: .16em; text-transform: uppercase; color: #a9c7e2; font-weight: 700;}
.bp-hero h1 {color: #fff; font-size: 1.85rem; margin: .25rem 0 .3rem 0; padding: 0; font-weight: 700;}
.bp-hero p {color: #d6e4f0; margin: 0; font-size: .98rem; max-width: 920px;}
.bp-banner {
    display: flex; flex-wrap: wrap; gap: .55rem 1.15rem; align-items: center;
    background: #f2f6fa; border: 1px solid #dbe6f0; border-radius: 12px;
    padding: .7rem .95rem; margin: .15rem 0 .95rem 0; font-size: .9rem;
}
.bp-banner .tag {
    display: inline-block; font-size: .67rem; font-weight: 700; letter-spacing: .06em;
    text-transform: uppercase; color: #12304f; background: #dce9f5;
    border-radius: 999px; padding: .15rem .5rem; margin-right: .35rem;
}
.bp-banner .tag.b {background: #d9f0e4; color: #155b3a;}
.bp-banner .tag.f {background: #eceff3; color: #4a5568;}
div[data-testid="stMetric"] {
    background: #fff; border: 1px solid #e1e8ef; border-radius: 12px;
    padding: .8rem 1rem; box-shadow: 0 2px 6px rgba(18,48,79,.04);
}
div[data-testid="stMetricLabel"] {font-size: .8rem; color: #5a6b7d;}
div[data-testid="stMetricValue"] {color: #12304f;}
.side-brand {padding: .35rem .1rem .55rem .1rem;}
.side-brand b {font-size: 1.05rem; color: #12304f;}
.side-brand span {font-size: .78rem; color: #6b7c8f;}
h4 {color: #12304f;}
</style>
"""


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def _bootstrap() -> bool:
    """Create DWD tables and ADS views once per server process."""
    ensure_schema()
    return True


# ---------------------------------------------------------------------------
# Sidebar : navigation and portfolio filters
# (Batch A / Batch B selectors live at the top of pages 2, 4 and 5.)
# ---------------------------------------------------------------------------
def render_sidebar(
    batches: pd.DataFrame,
) -> tuple[str, dict[str, list[str]]]:
    dims = load_dimensions()

    with st.sidebar:
        st.markdown(
            '<div class="side-brand">📊 <b>Business Plan</b><br>'
            "<span>Reinsurance planning model</span></div>",
            unsafe_allow_html=True,
        )
        page = st.radio(
            "Navigation",
            config.PAGES,
            key="nav_page",
            label_visibility="collapsed",
        )
        st.divider()
        st.markdown("##### Portfolio filters")

        def _options(column: str) -> list[str]:
            if dims.empty or column not in dims.columns:
                return []
            return sorted(dims[column].dropna().astype(str).unique().tolist())

        region_opts = _options("region")
        lob_opts = _options("lob")
        type_opts = _options("type")
        nature_opts = _options("nature")

        for key, opts in (
            ("f_region", region_opts),
            ("f_lob", lob_opts),
            ("f_type", type_opts),
            ("f_nature", nature_opts),
        ):
            sync_multi(key, opts)

        filters: dict[str, list[str]] = {
            "region": st.multiselect(
                "Region", region_opts, key="f_region", placeholder="All regions"
            ),
            "lob": st.multiselect(
                "LOB", lob_opts, key="f_lob", placeholder="All lines of business"
            ),
            "type": st.multiselect(
                "TYPE", type_opts, key="f_type", placeholder="All types"
            ),
            "nature": st.multiselect(
                "NATURE", nature_opts, key="f_nature", placeholder="All natures"
            ),
        }
        active = any(bool(values) for values in filters.values())
        st.button(
            "Clear filters",
            on_click=clear_filters,
            disabled=not active,
            width="stretch",
            key="clear_filters_btn",
        )
        st.caption("Empty selection = All. Filters apply to pages 2, 4 and 5.")
        st.divider()
        st.caption(f"Database · {config.DB_CONFIG.get('DB_NAME', '')}")

    return page, filters


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> None:
    st.markdown(APP_CSS, unsafe_allow_html=True)
    try:
        _bootstrap()
    except Exception as exc:
        st.error(
            "Database initialisation failed. Check the .env connection details "
            f"and network access.\n\n`{exc}`"
        )
        st.stop()

    if "nav_page" not in st.session_state or st.session_state.get("nav_page") not in config.PAGES:
        st.session_state["nav_page"] = config.PAGES[0]

    batches = load_batches()
    page, filters = render_sidebar(batches)
    show_flash()

    if page == PAGE_ADMIN:
        page_batch_admin.render(batches)
    elif page == PAGE_PLAN:
        page_business_plan.render(batches, filters)
    elif page == PAGE_DATA:
        page_data_management.render(batches)
    elif page == PAGE_UY:
        page_underwriting_year.render(batches, filters)
    elif page == PAGE_FY:
        page_financial_year.render(batches, filters)


if __name__ == "__main__":
    main()
