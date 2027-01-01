"""Portfolio Manager: a local Streamlit app that SUGGESTS trades. It never places them.

Run:  streamlit run main.py
"""
from __future__ import annotations

import html
import math
import os
import re
import sqlite3
import time
from pathlib import Path

import pandas as pd
import streamlit as st

from core import activity, autoimport, catchup, db, edits, gains, profiles, rebuild, sectors, snapshots, summary
from core import quit as quit_app
from core import updates
from core.db import COMBINED_SCOPE
from core import names as ticker_names
from core.classify import is_coin, likely_coins, share_class, suggest_groups
from core.prices import prices_as_of, prices_source, refresh_prices
from core.importer import TEMPLATE, normalize_last4, parse_holdings_csv, resolve_accounts
from core.words import count
from core.rebalance import (
    GAIN_NOTE,
    TAX_LABEL,
    UNASSIGNED,
    adds_up,
    allocation_table,
    blended_targets,
    buy_pick,
    by_ticker,
    cash_needed,
    cash_that_works,
    rollup_ticker_targets,
    values_after,
    whole_share_trades,
    wash_sales,
    wash_sales_placed,
    current_by_group,
    fit_min_trade,
    goal_progress,
    plan_group_trades,
    symbol_trades,
    term_note,
)

APP_DIR = Path(__file__).resolve().parent


def app_version() -> tuple[str, str]:
    """(version, release date) from app/VERSION.txt: line 1 is the version (like 1.0.0), line 2 the date."""
    try:
        lines = [x.strip() for x in (APP_DIR / "VERSION.txt").read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError:
        return "development copy", ""
    return (lines[0] if lines else "unknown"), (lines[1] if len(lines) > 1 else "")


db.use_profiles(profiles.path)
all_profiles = profiles.every()
profile_id = profiles.current()
profile_name = all_profiles.get(profile_id, "")
many_profiles = len(all_profiles) > 1  # nothing about profiles shows outside Settings until there are two
_file_tag = f"-{profiles.slug(profile_name) or profile_id}" if many_profiles else ""  # in the names of downloaded files


def md_text(text: str) -> str:
    """Text you typed, shown as it is in Markdown."""
    return re.sub(r"([\\`*_{}\[\]<>()#+\-.!|~$:])", r"\\\1", text)


def profile_link(pid: str, text: str) -> str:
    """A link that opens a profile in this tab. It loads the page again, so nothing typed or picked in one profile
    (Cash to add, a table being edited) can carry over to the other."""
    return f'<a class="profile-link" href="?profile={pid}" target="_self">{html.escape(text).replace("$", "&#36;")}</a>'


_ver = app_version()[0]
st.set_page_config(page_title="Portfolio Manager" + (f" {_ver}" if _ver not in ("development copy", "unknown") else "")
                   + (f" · {profile_name}" if many_profiles else ""),
                   layout="wide")


def _sticky_tabs_css() -> None:
    """Keep the tab bar and each tab's heading visible while scrolling."""
    st.markdown("""<style>
    /* The sticky bars take the page background from the app itself (every element between them and .stApp
       inherits it), so switching between light and dark mode updates them instantly with no hard-coded color. */
    .stApp *:has([role="tablist"]), .stApp *:has(h2.sticky-tab-heading) { background-color: inherit; }
    /* tab bar (Overview, Rebalance, ...) sticks just under Streamlit's top bar */
    [data-testid="stTabs"] [role="tablist"], [data-testid="stTabs"] [data-baseweb="tab-list"] {
        position: sticky; top: 3.75rem; z-index: 990; background-color: inherit;
    }
    /* each tab's main heading sticks just under the tab bar */
    [data-testid="stTabs"] [role="tabpanel"] [data-testid="stElementContainer"]:has(h2.sticky-tab-heading),
    [data-testid="stTabs"] [role="tabpanel"] .element-container:has(h2.sticky-tab-heading) {
        position: sticky; top: calc(3.75rem + 2.5rem); z-index: 980; background-color: inherit;
        padding-bottom: 0.6rem; margin-bottom: 0.5rem;
        border-bottom: 1px solid rgba(128, 128, 128, 0.28);
        box-shadow: 0 10px 12px -10px rgba(0, 0, 0, 0.3);  /* soft edge so scrolled content reads as underneath */
    }
    h2.sticky-tab-heading { margin: 0; padding: 0.5rem 0 0.25rem 0; }
    /* Tighter sidebar: less padding at the top, slimmer dividers, no gap for the hidden folder watcher */
    [data-testid="stSidebarUserContent"] { padding-top: 1.5rem; }
    [data-testid="stSidebar"] hr { margin: 0.4rem 0; }
    [data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap: 0.6rem; }
    [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(> :empty),
    [data-testid="stSidebar"] [data-testid="stElementContainer"]:empty { display: none; }
    [data-testid="stSidebar"] h2, [data-testid="stSidebar"] h3 { padding-top: 0.25rem; }
    h2.sticky-tab-heading .tab-sub { font-weight: 400; font-size: 0.72em; opacity: 0.65; }
    /* Main tabs: folder-style tabs; the selected one is filled with the theme color and joins the page */
    .st-key-main_tabs > div > [role="tablist"], .st-key-main_tabs [data-baseweb="tab-list"] {
        gap: 0.3rem; padding: 0.35rem 0 0 0; border-bottom: 2px solid rgba(128, 128, 128, 0.35);
    }
    .st-key-main_tabs [role="tab"] {
        padding: 0.45rem 1.1rem; height: auto; margin-bottom: -2px;
        border: 1px solid rgba(128, 128, 128, 0.3) !important; border-bottom: none !important;
        border-radius: 0.6rem 0.6rem 0 0; box-shadow: none !important;
        background-color: rgba(128, 128, 128, 0.08); transition: background-color 0.15s;
    }
    .st-key-main_tabs [role="tab"] p { font-size: 1.05rem; }
    .st-key-main_tabs [role="tab"]:hover { background-color: rgba(128, 128, 128, 0.16); }
    .st-key-main_tabs [role="tab"][aria-selected="true"] {
        background-color: currentColor; border-color: currentColor !important;  /* the tab's color is the theme color */
    }
    .st-key-main_tabs [role="tab"][aria-selected="true"] p { color: #fff; font-weight: 700; }
    .st-key-main_tabs [role="tab"]::after, .st-key-main_tabs [role="tab"]::before,
    .st-key-main_tabs .react-aria-SelectionIndicator,
    .st-key-main_tabs [data-baseweb="tab-highlight"], .st-key-main_tabs [data-baseweb="tab-border"] { display: none; }
    /* Hide Streamlit's own top-right menu (its theme picker would override Settings > Appearance) and Deploy button */
    [data-testid="stMainMenu"], [data-testid="stAppDeployButton"], .stAppDeployButton { display: none !important; }
    /* Cash to add: the Available cash link sits right under its entry box */
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] { gap: 0.25rem; }
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] .cash-acct { font-size: 0.875rem; line-height: 1.5rem; }
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] [data-testid="stColumn"] [data-testid="stMarkdownContainer"],
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] [data-testid="stColumn"] [data-testid="stMarkdownContainer"] p {
        margin: 0; padding: 0;
    }
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] [data-testid="stColumn"] [data-testid="stElementContainer"] { margin: 0; }
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] [data-testid="stColumn"]:last-child [data-testid="stButton"] {
        display: flex; justify-content: flex-end;
    }
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] button[kind="tertiary"] { min-height: 0; padding: 0; }
    [data-testid="stSidebar"] [class*="st-key-cashbox_"] button[kind="tertiary"] p { font-size: 0.8rem; line-height: 1.5rem; margin: 0; }
    [data-testid="stSidebar"] .st-key-refresh_box { gap: 0.2rem; }
    /* Overview and Rebalance sections: bordered cards with a shaded header band, kept compact */
    [class*="st-key-dsec_"] { padding: .75rem .9rem .5rem !important; gap: .6rem; }
    [class*="st-key-dsec_"] [data-testid="stHeading"] h3 {
        background: rgba(128, 128, 128, .12); border-radius: .5rem;
        padding: .4rem .75rem !important; margin: 0 0 .5rem !important;
    }
    [class*="st-key-dsec_"] [data-testid="stHeading"] { margin: 0 !important; }
    [class*="st-key-dsec_"] [data-testid="stHeading"] [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
    /* "Target by" sits right above its choices */
    [class*="st-key-dsec_"] [data-testid="stRadioGroup"] { min-height: 0 !important; padding-top: 0 !important; }
    [data-testid="stSidebar"] .sb-app-name {
        font-size: 1.35rem; font-weight: 700; line-height: 1.3; margin: -3rem 2.5rem 0.6rem 0;  /* up into the empty header row */
    }
    /* Profiles: the menu under the app name, and the links that open one */
    .st-key-profile_menu { margin-top: -0.6rem; }
    .st-key-profile_menu button { min-height: 0; padding: 0.3rem 0.6rem; }
    a.profile-link { display: block; padding: 0.35rem 0.5rem; border-radius: 0.4rem; color: inherit !important; text-decoration: none !important; }
    .st-key-profile_rows a.profile-link { display: inline-block; padding: 0.4rem 0.9rem; border: 1px solid rgba(128, 128, 128, 0.35); }
    a.profile-link:hover { background: rgba(128, 128, 128, 0.16); }
    .st-key-settings_links { display: none !important; }
    /* Holdings: the table's own toolbar opens left of the Columns menu, not over it, and without its own column button */
    [class*="st-key-hold_edit_"] [data-testid="stElementToolbar"] { right: 8.5rem; }
    [class*="st-key-hold_edit_"] [data-testid="stElementToolbarButton"]:has([aria-label="Show/hide columns"]) { display: none; }
    .st-key-dsec_hist { container: hist / inline-size; }  /* its width without the padding, as the chart in it has */
    .st-key-hist_pick { position: relative; z-index: 1; width: fit-content !important; gap: .6rem; }  /* above the chart, which can start behind it */
    .st-key-dsec_hist [data-testid="stElementToolbar"] { display: none; }  /* it would cover the range buttons */
    /* Rebalance: each account's status sits at the right end of its heading bar */
    [class*="st-key-dsec_acct_"] [data-testid="stHeading"] h3 > span { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; width: 100%; }
    [class*="st-key-dsec_acct_"] [data-testid="stHeading"] h3 > span > span { white-space: nowrap; }
    [class*="st-key-dsec_acct_"] [data-testid="stHeading"] h3 > span > .stMarkdownColoredText {  /* its tax type, faded like the tab headings */
        font-weight: 400; font-size: 0.72em; opacity: 0.65; color: inherit; margin: 0 auto 0 -0.6rem; }
    :is(.st-key-dsec_all, .st-key-dsec_goals) [data-testid="stHeading"] h3 > span { display: flex; justify-content: space-between; align-items: center; width: 100%; }  /* the links to their settings, at the right */
    :is(.st-key-dsec_all, .st-key-dsec_goals) [data-testid="stHeading"] h3 a { font-size: 0.7em; text-decoration: none; opacity: 0.7; }
    :is(.st-key-dsec_all, .st-key-dsec_goals) [data-testid="stHeading"] h3 a:hover { opacity: 1; }
    /* Overview: a box that folds has a title like the other boxes' headings */
    [class*="st-key-fold_"] summary [data-testid="stMarkdownContainer"] p { font-size: 1.5rem; font-weight: 600; line-height: 1.2; }
    .st-key-dsec_hist [data-testid="stHeading"] h3 .stMarkdownColoredText { font-weight: 400; font-size: 0.72em; opacity: 0.65; color: inherit; }  /* account shown, faded like the tab headings */
    /* Changes in value: increases green, decreases red (mixed with the text color so they read well in light and dark) */
    .chg-up { color: color-mix(in srgb, #16a34a 70%, currentColor) !important; }
    .chg-down { color: color-mix(in srgb, #ef4444 70%, currentColor) !important; }
    /* faded lines with a change in them: fade the text, not the whole line, so the colored change stays clear */
    [class*="st-key-dsec_"] [data-testid="stCaptionContainer"]:has(> p > .chg-up, > p > .chg-down) { opacity: 1; color: color-mix(in srgb, currentColor 60%, transparent); }
    /* savings goals and Rebalance: the amounts keep the full text color, the words around them are faded */
    [class*="st-key-dsec_"] [data-testid="stCaptionContainer"]:has(.amt) { opacity: 1; color: inherit; }
    .amt { font-weight: 600; }
    .dim { opacity: 0.6; }
    .st-key-div_row [data-testid="stColumn"] { min-width: 14rem; }  /* the table goes below the chart in a narrow window */
    /* side by side, or in a narrow box the amount to go right under the bar and the rest below it */
    .goal-line { display: flex; flex-wrap: wrap-reverse; align-items: baseline; gap: 0 1.5rem; }
    .goal-line > .goal-note { flex: 1 1 12rem; }
    .goal-line > .goal-left { margin-left: auto; text-align: right; }
    .st-key-total_change { margin-top: -1.5rem; }  /* right under the Total value number */
    .st-key-total_split { margin-top: -1rem; }
    .st-key-dsec_goals [data-testid="stElementContainer"]:has([data-testid="stProgress"]) { margin-top: -1rem; }  /* the same for a goal's progress */
    /* No empty space above the tabs: the main area starts right under Streamlit's top bar (3.75rem, where the
       tab bar also sticks), and the hidden helpers above the tabs don't add gaps */
    [data-testid="stMainBlockContainer"] { padding-top: 3.75rem; padding-bottom: 1rem; }  /* and no empty scroll past the last section */
    [data-testid="stLayoutWrapper"]:has(> .st-key-settings_links),
    :is([data-testid="stMainBlockContainer"], [role="dialog"]) [data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > style:only-child) { display: none; }
    @media (max-width: 1100px) {  /* a narrow window: less empty space at the sides */
        [data-testid="stMainBlockContainer"] { padding-left: 2rem; padding-right: 2rem; }
    }
    /* A big amount gets smaller in a narrow box, so it isn't cut off */
    [data-testid="stMetric"] { container-type: inline-size; }
    [data-testid="stMetricValue"] { font-size: min(2.25rem, 15cqw); }
    /* Getting started steps above the tabs */
    .st-key-getting_started { border: 1px solid rgba(128, 128, 128, .3); border-radius: .7rem;
        padding: .6rem .9rem .2rem; margin-bottom: .4rem; }
    .st-key-getting_started .gs-title { font-weight: 700; font-size: .95rem; margin-bottom: .35rem; }
    [class*="st-key-gstep_"] button { min-height: 0; padding: .15rem .65rem .15rem .55rem; border-radius: 1rem;
        background: rgba(128, 128, 128, .12); font-size: .85rem; }
    [class*="st-key-gstep_"] button p { font-size: .85rem; }
    [class*="st-key-gstep_done_"] button { opacity: .65; }
    [class*="st-key-gstep_"][class*="_on_"] button { outline: 2px solid currentColor; outline-offset: -1px; opacity: 1; }
    [class*="st-key-gstep_"][class*="_on_"] button p { font-weight: 600; }
    .st-key-gs_steps { flex-wrap: wrap; row-gap: .35rem; }
    [data-testid="stColumn"]:has(.st-key-gs_hide) { flex: 0 0 auto; width: auto; min-width: max-content; }
    [data-testid="stColumn"]:has(.st-key-gs_hide) * { overflow: visible; text-overflow: clip; }
    .st-key-gs_back button { min-height: 0; padding: 0; font-size: .85rem; }
    /* Sidebar footer (disclaimer + version) sits at the bottom of the sidebar, or right after the rest if it scrolls */
    [data-testid="stSidebarContent"] { display: flex; flex-direction: column; }
    [data-testid="stSidebarUserContent"] { flex: 1 0 auto; display: flex; flex-direction: column; padding-bottom: 1rem !important; }
    [data-testid="stSidebarUserContent"] > div { flex: 1 0 auto; display: flex; flex-direction: column; }
    [data-testid="stSidebarUserContent"] > div > [data-testid="stVerticalBlock"] { flex: 1 0 auto; }
    [data-testid="stSidebar"] [data-testid="stLayoutWrapper"]:has(> .st-key-sb_bottom),
    [data-testid="stSidebar"] .st-key-sb_bottom { margin-top: auto; }
    .st-key-sb_bottom { gap: .4rem; }
    .st-key-sb_footer { border-top: 1px solid rgba(128, 128, 128, .25); padding-top: .6rem; }
    /* Row spacing matches RFP Builder; this beats the sidebar-wide 0.6rem block gap above */
    [data-testid="stSidebar"] [data-testid="stVerticalBlock"].st-key-sb_footer { gap: .2rem; }
    /* Small, faded version line at the bottom of the sidebar (a button that opens Settings > About) */
    [role="dialog"] hr { margin: .5rem 0; }  /* Settings: Streamlit leaves 2rem above and below a line */
    .st-key-about_version hr { margin: 0; }
    /* Settings can be moved and resized (the page script sets data-box: normal until then, own after that) */
    [data-box="normal"] h2, [data-box="own"] h2 { cursor: move; user-select: none; touch-action: none; }
    [data-box="normal"]::after, [data-box="own"]::after { content: ""; position: absolute; right: 4px; bottom: 4px; width: 12px; height: 12px; cursor: nwse-resize;
        touch-action: none; opacity: .5; background: linear-gradient(135deg, transparent 50%, currentColor 50% 58%, transparent 58% 72%, currentColor 72% 80%, transparent 80%); }
    [data-box="own"] { position: fixed !important; margin: 0 !important; max-width: none !important; left: var(--pm-box-x); top: var(--pm-box-y);
        width: var(--pm-box-w) !important; height: var(--pm-box-h); max-height: var(--pm-box-most); }
    [data-box="own"] > [role="dialog"] { width: 100%; max-height: inherit; min-height: 0; }
    [data-box="own"] > [role="dialog"] > h2 + div { overflow: auto; min-height: 0; }
    [data-box="own"] [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-settings_nav) { flex-wrap: nowrap; }  /* the sections stay beside the menu */
    [data-box="own"] [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-settings_nav) > [data-testid="stColumn"] { min-width: 0; }
    [data-box="own"] [data-testid="stColumn"]:has(.st-key-settings_nav) { flex-shrink: 0; min-width: 7.5rem !important; }
    /* The question before an update: a popup over Settings, in the dialog's own background color */
    [role="dialog"]:has(.st-key-update_ask), [role="dialog"] *:has(.st-key-update_ask) { background-color: inherit; }
    .st-key-update_ask { position: fixed; top: 50%; left: 50%; transform: translate(-50%, -50%); z-index: 1000;
        width: min(30rem, 90%); padding: 1.25rem 1.5rem 1.5rem; background-color: inherit; border-radius: .75rem;
        border: 1px solid rgba(128, 128, 128, .35); box-shadow: 0 0 0 200vmax rgba(0, 0, 0, .5); }
    .st-key-update_ask::before { content: ""; position: fixed; inset: -200vmax; z-index: -1; }  /* nothing behind it can be clicked */
    .st-key-sidebar_version { flex-wrap: wrap; gap: .2rem .3rem; }
    .st-key-sidebar_version > :has(.st-key-update_note), .st-key-sidebar_version .st-key-update_note { flex: 0 0 auto; width: auto; }
    .st-key-sidebar_version button { min-height: 0; padding: 0; opacity: 0.55; }
    .st-key-sidebar_version button p { font-size: 0.75rem; }
    .st-key-sidebar_version button:hover { opacity: 0.9; text-decoration: underline; }
    /* "Update available" is a small outlined button, as in RFP Builder */
    .st-key-sidebar_version .st-key-update_note button { opacity: 1; padding: 0 .4rem; text-decoration: none; }
    /* Settings and Quit sit under the version line, slightly bigger and with the same faded look */
    .st-key-open_settings button, .st-key-quit_btn button { min-height: 0; padding: 0; opacity: 0.55; }
    .st-key-open_settings button p, .st-key-open_settings button span,
    .st-key-quit_btn button p, .st-key-quit_btn button span { font-size: 0.875rem; }
    .st-key-open_settings button:hover, .st-key-quit_btn button:hover { opacity: 0.9; }
    </style>""", unsafe_allow_html=True)


def show_help() -> bool:
    """Settings > Appearance > Show help text. Off: the long explanations are behind a ? (warnings, results and questions always show)."""
    return db.get_setting("show_help", "1") == "1"


def tab_heading(text: str, account: str | None = None, about: str | None = None) -> None:
    """Sticky tab heading; `account` (the one picked in the sidebar) is shown after the title. `about` explains the tab."""
    sub = f' <span class="tab-sub">· {html.escape(account)}</span>' if account else ""
    st.markdown(f'<h2 class="sticky-tab-heading">{text}{sub}</h2>', unsafe_allow_html=True)
    if about:
        help_note(about, f"About {text}")


def settings_heading(title: str, about: str) -> None:
    """A heading in Settings with a long explanation below it, or behind a ? (see show_help)."""
    st.subheader(title, help=None if show_help() else about)
    if show_help():
        st.caption(about)


def help_note(about: str, short: str) -> None:
    """A long explanation, or just `short` with the rest behind a ? (see show_help)."""
    if show_help():
        st.caption(about)
    else:
        st.caption(short, help=about)


_sticky_tabs_css()
if profile_id not in all_profiles:  # removed in another tab
    st.subheader("This profile was removed")
    st.html(f"<p>{profile_link(profiles.MAIN, 'Open ' + all_profiles[profiles.MAIN])}</p>")
    st.stop()
if profile_id != profiles.MAIN:
    db.init_db(db.main_path())  # holds the settings every profile shares
db.init_db()
profiles.note_used(profile_id)
if many_profiles and st.query_params.get("profile") != profile_id:
    st.query_params["profile"] = profile_id  # so reloading the page stays in this profile
elif not many_profiles and "profile" in st.query_params:
    del st.query_params["profile"]

# Theme colors: (light mode shade, dark mode shade). "Default" keeps Streamlit's own color.
THEME_COLORS = {
    "Default": None,
    "Blue": ("#1f6feb", "#4c8dff"),
    "Teal": ("#0e7c86", "#2bb3bf"),
    "Green": ("#1a7f37", "#3fb950"),
    "Purple": ("#7c4dcc", "#a07cf0"),
    "Orange": ("#c2560c", "#f0883e"),
    "Gray": ("#57606a", "#9aa4ae"),
}


def _primary_color() -> str:
    """The theme color that is showing now."""
    chosen = db.get_setting("theme", "") or "system"  # the browser still names the computer's mode when the page opens
    dark = (getattr(getattr(st.context, "theme", None), "type", None) if chosen == "system" else chosen) == "dark"
    shades = THEME_COLORS.get(db.get_setting("theme_color", "Default")) or ("#c53948", "#cf4250")
    return shades[1 if dark else 0]


if st.session_state.get("quitting"):  # Quit was clicked: show a stopped page, then stop the app
    st.subheader("Portfolio Manager has stopped")
    st.write("You can close this tab. Your data is saved. To start the app again, open Portfolio Manager.bat.")
    st.iframe("""<script>
const d = window.parent.document;
const s = d.createElement("style");  // hide Streamlit's "Connection error" box once the server is gone
s.textContent = '[data-testid="stDialog"],[role="dialog"]{display:none!important}';
d.head.appendChild(s);
const o = d.createElement("div");
o.style.cssText = "position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;"
  + "flex-direction:column;gap:.5rem;font-family:sans-serif;text-align:center;padding:2rem;"
  + "background:" + getComputedStyle(d.body).backgroundColor + ";color:" + getComputedStyle(d.body).color;
o.innerHTML = "<h2 style='margin:0'>Portfolio Manager has stopped</h2>"
  + "<p style='margin:0;opacity:.75'>You can close this tab. Your data is saved.</p>";
d.body.appendChild(o);
// Close the tab from the page itself: a script in this frame isn't allowed to. Browsers allow it when the tab
// has shown only this page (as the launcher opens it); otherwise the "has stopped" message above stays.
const k = d.createElement("script"); k.textContent = "try { window.close(); } catch (e) {}"; d.body.appendChild(k);
</script>""", height=1)
    quit_app.stop_soon()
    st.stop()

if st.session_state.get("installing"):  # Install update was chosen, and the new files are ready for run.py
    _new, _python = st.session_state["installing"]
    _wait = ("This version has a newer Python, so it can take a few minutes. A new black window takes over and shows the progress: keep it open. "
             if _python else "This usually takes less than a minute. Keep the black window open: it shows the progress. ") + "This page then opens again by itself."
    st.subheader(f"Installing version {_new}")
    st.write(_wait)
    st.iframe("""<script>
const d = window.parent.document;
// It runs in the page itself, because this frame is gone once the app has stopped
const k = d.createElement("script");
k.textContent = `(() => {
  const s = document.createElement("style");
  s.textContent = '[data-testid="stDialog"],[role="dialog"]{display:none!important}'
    + '.pm-bar{width:min(24rem,80%);height:.5rem;margin-top:.75rem;border-radius:.25rem;overflow:hidden;background:rgba(128,128,128,.25)}'
    + '.pm-bar i{display:block;width:30%;height:100%;border-radius:.25rem;background:COLOR;animation:pm-move 1.6s ease-in-out infinite alternate}'
    + '@keyframes pm-move{from{margin-left:0}to{margin-left:70%}}'
    + '@media (prefers-reduced-motion:reduce){.pm-bar i{width:100%;animation:pm-fade 2s ease-in-out infinite alternate}}'
    + '@keyframes pm-fade{from{opacity:.35}to{opacity:.8}}';
  document.head.appendChild(s);
  const o = document.createElement("div");
  o.setAttribute("role", "status");
  o.style.cssText = "position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;"
    + "flex-direction:column;gap:.5rem;font-family:sans-serif;text-align:center;padding:2rem;"
    + "background:" + getComputedStyle(document.body).backgroundColor + ";color:" + getComputedStyle(document.body).color;
  o.innerHTML = "<h2 style='margin:0'>Installing version NEW</h2><p style='margin:0;opacity:.75;max-width:36rem'></p>"
    + "<div aria-hidden='true' class='pm-bar'><i></i></div>"
    + "<div aria-hidden='true' style='opacity:.75;font-variant-numeric:tabular-nums'>0:00</div>";
  const text = o.querySelector("p");
  text.textContent = "WAIT";
  document.body.appendChild(o);
  const begin = Date.now(), [bar, time] = o.querySelectorAll("div");
  const tick = setInterval(() => {  // the app can't say how far it is while it's stopped, so only the time
    const seconds = Math.floor((Date.now() - begin) / 1000);
    time.textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  }, 500);
  let stopped = false;
  const look = async () => {
    let up = false;
    try { up = (await fetch("/_stcore/health", { cache: "no-store" })).ok; } catch (e) {}
    if (!up) stopped = true;
    if (up && (stopped || Date.now() - begin > 30000)) {
      const to = new URL(location.href);
      to.searchParams.set("updated", "NEW");
      return location.replace(to);
    }
    if (Date.now() - begin > 900000) {
      text.textContent = "The app hasn't started again. The black window says what happened.";
      clearInterval(tick);
      bar.remove();
      time.remove();
      return;
    }
    setTimeout(look, 700);
  };
  setTimeout(look, 700);
})();`;
d.body.appendChild(k);
</script>""".replace("NEW", _new).replace("WAIT", _wait).replace("COLOR", _primary_color()), height=1)
    quit_app.stop_soon(1.5, updates.INSTALL)
    st.stop()

if "updated" in st.query_params:  # the page opened again after an update
    _new, _ver = st.query_params["updated"], app_version()[0]
    del st.query_params["updated"]
    st.session_state["flash"] = (
        ("success", f"Portfolio Manager {_ver} is installed. What's new is in [⚙️ Settings > About](?go=settings-about).") if _new == _ver
        else ("warning", f"The update couldn't be installed, so {_ver} is still here. The black window says why. Your data wasn't changed."))

# ---- appearance (Settings > Appearance) ----
FONT_SIZES = {"Small": 14, "Default": 16, "Large": 18, "Extra large": 20}


THEMES = {"Use system default": "system", "Light": "light", "Dark": "dark"}


def _apply_appearance() -> None:
    """Theme and text size from the saved settings. Streamlit picks up a theme change on the next run,
    so if the browser isn't showing the chosen theme yet, rerun once. Going back to the system default
    needs a page reload, because the browser keeps the last forced theme until then."""
    from streamlit import config as _st_config
    if st.query_params.get("open") == "appearance":  # reopened after the reload below
        del st.query_params["open"]
        st.session_state.update(settings_open=True, settings_section="Appearance")
    want = db.get_setting("theme", "") or "system"
    size = FONT_SIZES.get(db.get_setting("font_size", "Default"), 16)
    changed = False
    if want in ("light", "dark") and _st_config.get_option("theme.base") != want:
        _st_config.set_option("theme.base", want)
        changed = True
    if want == "system" and _st_config.get_option("theme.base") is not None:
        _st_config.set_option("theme.base", None)
    # Theme color. With "Use system default" it is set per mode (theme.light.* / theme.dark.*) so the app
    # still follows the computer; those per-mode options override theme.base, so a forced Light or Dark
    # theme uses the plain theme.primaryColor instead.
    shades = THEME_COLORS.get(db.get_setting("theme_color", "Default"))
    wanted = {"theme.primaryColor": None, "theme.light.primaryColor": None, "theme.dark.primaryColor": None}
    if shades and want == "system":
        wanted.update({"theme.light.primaryColor": shades[0], "theme.dark.primaryColor": shades[1]})
    elif shades:
        wanted["theme.primaryColor"] = shades[1] if want == "dark" else shades[0]
    for opt, val in wanted.items():
        if _st_config.get_option(opt) != val:
            _st_config.set_option(opt, val)
            changed = True
    # Text size is done with CSS, not theme.baseFontSize: any theme option makes Streamlit use a custom
    # theme, which would stop "Use system default" from following the computer's light/dark setting.
    if _st_config.get_option("theme.baseFontSize") is not None:
        _st_config.set_option("theme.baseFontSize", None)
    if size != 16:
        st.markdown(f"<style>html {{ font-size: {size}px !important; }}</style>", unsafe_allow_html=True)
    if st.session_state.pop("_reload_for_theme", False):
        st.query_params["open"] = "appearance"
        st.iframe("<script>setTimeout(() => window.parent.location.reload(), 150);</script>", height=1)
        st.stop()
    shown = getattr(getattr(st.context, "theme", None), "type", None)
    if (changed or (want != "system" and shown and shown != want)) and not st.session_state.get("_appearance_retry"):
        st.session_state["_appearance_retry"] = True
        st.rerun()
    st.session_state["_appearance_retry"] = False


_apply_appearance()
# The update bar has the theme color. Savings goals are always blue, as red and green mean a loss and a gain in this app
st.html("<style>" + "".join(f'.st-key-{box} [data-testid="stProgress"] [role="progressbar"] > div > div {{ background-color: {color} !important; }}'
                            for box, color in (("update_ask", _primary_color()), ("dsec_goals", "#1c83e1"))) + "</style>")

MONEY = st.column_config.NumberColumn(format="dollar")
PCT = st.column_config.NumberColumn(format="%.1f%%")


def signed_points(x: float) -> str:
    """Drift like +5.3 or −1.9, and 0.0 without a sign."""
    x = 0.0 if abs(x) < 0.05 else x
    return f"{x:+.1f}".replace("-", "−") if x else "0.0"


def money(x: float) -> str:
    return f"${x:,.2f}"


def amount_note(text: str) -> str:
    """A caption (as HTML) with faded words and its dollar amounts, written {{$1.00}}, standing out."""
    text = html.escape(text, quote=False).replace("$", r"\$")
    text = re.sub(r"\{\{(.*?)\}\}", r"</span><b class='amt'>\1</b><span class='dim'>", text)
    return f"<span class='dim'>{text}</span>"


def by_theme(light: str, dark: str) -> str:
    """A color for table cells, which can't follow the theme by themselves."""
    chosen = db.get_setting("theme", "") or "system"
    return dark if (st.context.theme.type if chosen == "system" else chosen) == "dark" else light


def faded_color() -> str:
    return by_theme("#8a8a8a", "#8f8f8f")


def show_allocation(table: pd.DataFrame, label: str = "Group") -> None:
    t = table.copy()
    t["Status"] = t["Out of band"].map({True: "⚠️ Out of band", False: "OK"})
    t = t.rename(columns={"Group": label})
    # Biggest holdings first; targets you don't hold yet (value 0) follow, biggest target first.
    t = t.sort_values(["Value", "Target value"], ascending=False, na_position="last", kind="stable")
    t = t.drop(columns=["Out of band"])
    cols = list(t.columns)
    if "Target value" in cols and "Value" in cols:  # Target value sits right after Value
        cols.remove("Target value")
        cols.insert(cols.index("Value") + 1, "Target value")
    if "After trades %" in cols:
        # Current and after-trades values share a cell: "12.8% → 50.0%", "−37.2 → 0.0"; Target % comes first.
        t["Current → after %"] = [f"{c:.1f}% → {a:.1f}%" for c, a in zip(t["Current %"], t["After trades %"])]
        t["Drift → after (pts)"] = [f"{signed_points(d)} → {signed_points(a)}" for d, a in zip(t["Drift (pts)"], t["After drift (pts)"])]
        for c in ("Current %", "After trades %", "Drift (pts)", "After drift (pts)"):
            cols.remove(c)
        i = cols.index("Target %") + 1
        cols[i:i] = ["Current → after %", "Drift → after (pts)"]
    warn = f"color: {by_theme('#b45309', '#fbbf24')}; font-weight: 600"
    faded = f"color: {faded_color()}"
    drift_col = "Drift → after (pts)" if "Drift → after (pts)" in cols else "Drift (pts)"

    def _row_style(row: pd.Series) -> list[str]:
        out = row["Status"] != "OK"
        return [warn if out and c in (drift_col, "Status") else faded if c == "Status" else "" for c in row.index]

    st.dataframe(
        t[cols].style.apply(_row_style, axis=1).format({c: signed_points for c in ("Drift (pts)",) if c in cols}),
        hide_index=True,
        width="stretch",
        column_config={
            "Value": MONEY,
            "Target value": MONEY,
            "Current %": PCT,
            "Target %": PCT,
            "Current → after %": st.column_config.TextColumn(alignment="right", 
                help="Share of the account now → once every suggested trade below is placed."),
            "Drift → after (pts)": st.column_config.TextColumn(alignment="right", 
                help="Points away from target now → once every suggested trade below is placed."),
        },
    )


TB_LABELS = ["Groups", "Individual tickers"]


def target_by_radio(account_id: int, current: str, where: str) -> str:
    """Groups / Individual tickers switch for one account. The database is the source of truth,
    so the Rebalance and Targets tab switches always agree."""
    key = f"tb_{where}_{account_id}"
    st.session_state[key] = TB_LABELS[1] if current == "ticker" else TB_LABELS[0]
    st.radio(
        "Target by", TB_LABELS, horizontal=True, key=key,
        on_change=lambda: db.set_target_by(account_id, "ticker" if st.session_state[key] == TB_LABELS[1] else "group"),
        help="Groups: targets are % per asset class. Individual tickers: targets are % per ticker. "
             "Both sets of targets are kept, so you can switch back and forth.",
    )
    return current


def show_current_only(current: pd.Series, label: str = "Group") -> None:
    """Current distribution when no targets are set yet."""
    total = float(current.sum())
    t = pd.DataFrame({label: current.index, "Value": current.values,
                      "Current %": (current.values / total * 100) if total else 0.0})
    st.dataframe(t.sort_values("Value", ascending=False), hide_index=True, width="stretch",
                 column_config={"Value": MONEY, "Current %": PCT})


# Every sector keeps its color, whatever its rank, in the bars and the pie
SECTOR_COLORS = {
    "Technology": "#257de0", "Financials": "#008a17", "Health Care": "#ec4647", "Consumer Cyclical": "#f47230",
    "Communication Services": "#6a4ce2", "Industrials": "#8a5a2b", "Consumer Defensive": "#00b894", "Energy": "#f2a600",
    "Utilities": "#12b5d6", "Real Estate": "#ee7fac", "Basic Materials": "#8f9a1c",
    "Bonds": "#4f6d9a", "Cash Equivalents": "#86c95f", "Crypto": "#b53cc4", "Commodities": "#c9a077", "Unknown": "#b4b4b4",
}
OTHER_COLOR = "#7a7a7a"  # the small sectors the pie puts together


SWATCH = st.column_config.TextColumn(" ", width=28, pinned=True)  # only a pinned column keeps its width when the others stretch


def sector_swatches(table: pd.DataFrame):
    """A table with a Sector column, with each sector's color from the chart in a narrow column before it."""
    table = table.reset_index(drop=True)
    table.insert(0, "Color", "")
    return table.style.apply(lambda _: [f"background-color: {SECTOR_COLORS.get(x, OTHER_COLOR)}" for x in table["Sector"]], subset=["Color"])


def sector_chart(summ: pd.DataFrame, kind: str = "Bars") -> None:
    """Bars: % label at each bar end. Pie: the 7 biggest sectors plus Other. Hover tooltips on both, and the same color per sector.

    Text colors come from Streamlit's chart theme (the % labels: from the page) so they follow light/dark switches without a rerun.
    """
    import altair as alt

    tip = [alt.Tooltip("Sector:N"), alt.Tooltip("Value:Q", format="$,.0f"),
           alt.Tooltip("%:Q", format=".1f", title="% of holdings")]
    if kind == "Pie":
        data = summ[["Sector", "Value", "%"]].copy()
        folded = len(data) > 8
        if folded:  # too many slices to tell apart: fold the smallest into Other
            top, rest = data.iloc[:7], data.iloc[7:]
            data = pd.concat([top, pd.DataFrame({"Sector": [f"Other ({len(rest)} sectors)"],
                                                 "Value": [rest["Value"].sum()], "%": [rest["%"].sum()]})],
                             ignore_index=True)
        data["Legend"] = data["Sector"] + "  " + data["%"].map(lambda v: f"{v:.1f}%")
        colors = [SECTOR_COLORS.get(x, OTHER_COLOR) for x in data["Sector"]]
        chart = alt.Chart(data).mark_arc(innerRadius=70, padAngle=0.012, cornerRadius=3, strokeWidth=0).encode(
            theta=alt.Theta("Value:Q", stack=True),
            color=alt.Color("Legend:N", sort=list(data["Legend"]), title=None,
                            scale=alt.Scale(domain=list(data["Legend"]), range=colors),
                            legend=alt.Legend(orient="right", labelLimit=260, symbolType="circle")),
            order=alt.Order("Value:Q", sort="descending"),
            tooltip=tip,
        ).properties(height=340)
        st.altair_chart(chart, width="stretch")
        if len(summ) > 8:
            st.caption("The pie shows the 7 biggest sectors; the rest are grouped as Other. The table below has every sector.")
        return
    data = summ.assign(Label=summ["%"].map(lambda v: f"{v:.1f}%"))
    order = list(data["Sector"])
    base = alt.Chart(data).encode(
        y=alt.Y("Sector:N", sort=order, title=None, axis=alt.Axis(labelLimit=220, ticks=False, domain=False, labelOverlap=False)),
        x=alt.X("%:Q", title="% of holdings", axis=alt.Axis(grid=True, gridOpacity=0.15, domain=False, tickCount=5)),
        tooltip=tip,
    )
    bars = base.mark_bar(cornerRadiusEnd=4, size=16).encode(
        color=alt.Color("Sector:N", legend=None, scale=alt.Scale(domain=order, range=[SECTOR_COLORS.get(x, OTHER_COLOR) for x in order])))
    # text marks aren't covered by Streamlit's chart theme (they'd be black): currentColor takes the page's text color
    labels = base.mark_text(align="left", dx=4, color="currentColor", opacity=0.75).encode(text="Label:N")
    st.altair_chart((bars + labels).properties(height=22 * len(data) + 75), width="stretch")


# .chg-up and .chg-down for texts drawn in a chart, which has no CSS classes
CHANGE_COLORS = {"+": "color-mix(in srgb, #16a34a 70%, currentColor)", "−": "color-mix(in srgb, #ef4444 70%, currentColor)"}


def colored_change(text: str) -> str:
    """summary.change_text as HTML: green for an increase, red for a decrease (.chg-up and .chg-down)."""
    cls = {"+": "chg-up", "−": "chg-down"}.get(text[0], "")
    return f"<span class='{cls}'>{text.replace('<', '&lt;')}</span>"


def fold_box(label: str, key: str):
    """Overview: a box that opens and closes with a click on its title, closed at first. How it was left is remembered (setting "<key>_open")."""
    if key not in st.session_state:
        st.session_state[key] = _flag(f"{key}_open", "0")
    return st.expander(label, key=key, on_change=lambda: db.set_setting(f"{key}_open", "1" if st.session_state[key] else "0"))


@st.cache_data(show_spinner=False, max_entries=16)
def _history_chart(s: pd.DataFrame, scale: float, beside: int, rows: int, wide: int, places: list[tuple[int, int]], room: int) -> None:
    """Value over time's line with the day's numbers above it. Kept and shown again while its data is the same, as making it is slow."""
    import altair as alt

    hover = alt.selection_point(fields=["day"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    s = s.copy()
    s["newest"] = s["day"] == s["day"].max()
    for col in ("prev", "since"):
        s[f"{col}_color"] = s[col].str[:1].map(CHANGE_COLORS).fillna("currentColor")
    # Up to a week: one date label per day. Left to itself the chart would add labels within a day, repeating the date.
    short = (pd.to_datetime(s["day"].max()) - pd.to_datetime(s["day"].min())).days <= 7
    ticks = alt.TimeIntervalStep(interval="day", step=1) if short else 6
    # The day's numbers go beside the range buttons and the switch: the chart is moved up behind them, and the numbers are centered right of
    # them. In a narrow box they're centered below. The y axis has a fixed width, so where the box starts is known.
    axis = round((14 + 7 * len(f"${s['total'].max():,.0f}")) * scale)
    is_wide = f"width > {wide - axis}"
    base = alt.Chart(s).encode(
        x=alt.X("day:T", title=None, axis=alt.Axis(format="%b %-d", grid=False, tickCount=ticks, labelOverlap=True)),
        y=alt.Y("total:Q", title=None, scale=alt.Scale(zero=False, nice=True, rangeMax=alt.ExprRef(f"{is_wide} ? {rows + 14} : 56")),  # the line stays below the day's numbers
                axis=alt.Axis(format="$,.0f", minExtent=axis, maxExtent=axis, grid=True, gridOpacity=0.15, domain=False, ticks=False, tickCount=4)))
    # tooltip=None on every mark, or Streamlit shows a box with the raw data
    line = base.mark_line(color="#2f86e8", strokeWidth=2, tooltip=None)
    # A dot per saved day, bigger under the pointer. On a long range they'd merge into a thick line, so only that one shows.
    size, faint = (30, 1) if len(s) <= 95 else (70, 0)
    dots = base.mark_point(color="#2f86e8", filled=True, opacity=1, tooltip=None).encode(
        size=alt.condition(hover, alt.value(80), alt.value(size)),
        opacity=alt.condition(hover, alt.value(1), alt.value(faint))).add_params(hover)
    rule = base.mark_rule(color="gray", opacity=0.35, tooltip=None).transform_filter(hover)
    # The numbers of the day under the pointer, or of the newest day, across the top of the chart. Drawn by the chart itself, so
    # hovering doesn't rerun the app.
    shown = alt.Chart(s).transform_filter({"or": [
        {"param": hover.name, "empty": False},
        {"and": ["datum.newest", {"param": hover.name, "empty": True}]}]})
    top = []
    start = f"({is_wide} ? {beside - axis} : {-axis})"
    avail = f"(width - ({start}))"
    fit = f"min(1, {avail} / {room})"  # closer together when there isn't room for all of it
    for (left, width), label, value, color in zip(places, ("date", "label", "since_label"), ("value", "prev", "since"), (None, "prev_color", "since_color")):
        place = dict(tooltip=None, align="left", baseline="top", x=alt.ExprRef(f"{start} + max(0, ({avail} - {room}) / 2) + {left} * {fit}"),
                     limit=alt.ExprRef(f"{width} * {fit}"))
        top.append(shown.mark_text(y=alt.ExprRef(f"{is_wide} ? {round(21 * scale)} : 0"), fontSize=12, color="currentColor", opacity=0.6, **place).encode(text=f"{label}:N"))
        big = shown.mark_text(y=alt.ExprRef(f"{is_wide} ? {round(56 * scale)} : 17"), fontSize=14 if color else 17, fontWeight=600, color="currentColor", **place).encode(text=f"{value}:N")
        top.append(big.encode(color=alt.Color(f"{color}:N", scale=None, legend=None)) if color else big)
    st.altair_chart(alt.layer(line, rule, *top, dots).properties(height=300), width="stretch")


def value_history_box() -> None:
    """Overview: total value over time, of every account or the one picked in the sidebar."""
    with st.container(border=True, key="dsec_hist"):
        st.subheader(f"Value over time :gray[· {picked.replace(']', '\\]')}]")  # the account shown, faded like the tab headings
        hist = db.history_df()
        days = hist["day"].nunique() if len(hist) else 0
        if days < 2:
            st.caption("This chart fills in as you use the app: it saves the total value of your accounts once a day, "
                       "so a line appears from your second day.")
            return
        pickers = st.container(key="hist_pick")  # the day's numbers are to the right of these, when there's room
        rng = pickers.segmented_control("Range", list(summary.RANGES), default="All", key="hist_range", required=True,
                                        label_visibility="collapsed") or "All"
        acct_id = picked_id
        acts = all_activity
        _cfg_widget_value("chart_flows", _flag("chart_flows", "1"))
        with_flows = pickers.toggle("Include deposits and withdrawals", key="cfg_chart_flows",
                               on_change=lambda: db.set_setting("chart_flows", "1" if st.session_state["cfg_chart_flows"] else "0"),
                               help="Off shows only what your investments did: money you added or took out (the deposits, withdrawals and "
                                    "transfers on the Activity tab) doesn't count as change. Dividends and interest stay in, as they're earnings. "
                                    "An account you add later counts as money added.\n\nThe line ends at your real total. Earlier days are "
                                    "raised by the money you added after them, or lowered by what you took out, so they aren't what you had then. "
                                    "When more was taken out than is left, the line starts at your real total instead of ending there.\n\n"
                                    "The percent is worked out day by day, so a large deposit doesn't distort it.")
        s = (summary.total_series(hist, rng, account_id=acct_id) if with_flows
             else activity.series_without_flows(hist, acts, rng, account_id=acct_id))
        if len(s) < 2:
            who = "" if acct_id is None else f" for {md_text(picked)}"
            st.caption(f"Not enough days saved{who} in this range yet." + (" Choose All to see everything." if rng != "All" else ""))
            return
        from_start = s.attrs.get("from_start", False)
        scale = FONT_SIZES.get(db.get_setting("font_size", "Default"), 16) / 16
        s = summary.hover_lines(s)
        beside, rows = round(345 * scale), round(76 * scale)  # the width and height of the buttons and the switch
        places, room = summary.number_places(s)
        wide = beside + max(450, room)  # the width of the box from where the numbers fit beside them
        st.html(f"<style>@container hist (min-width: {wide + 10}px) {{ .st-key-hist_chart {{ margin-top: calc(-{rows}px - .6rem); }} }}</style>")
        with st.container(key="hist_chart"):
            _history_chart(s, scale, beside, rows, wide, places, room)
        st.caption("Cash you add or take out counts as change, so this is your total value, not your investment return." if with_flows else
                   "Deposits, withdrawals and transfers on the [Activity tab](?go=tab-activity) are left out, so this is what your investments did."
                   + (" Most of the money was taken out, so the line starts at the real total instead of ending there." if from_start else ""))
        waiting = acts[acts["counts"].isna()] if acct_id is None else acts[acts["counts"].isna() & (acts["account_id"] == acct_id)]
        if len(waiting) and not with_flows:
            st.caption(f"{len(waiting)} entr{'y is' if len(waiting) == 1 else 'ies are'} waiting for the account's next import or edit before counting here.")
        if not with_flows and activity.repeats():
            st.caption("An imported entry may repeat one you have. Answer on the [Activity tab](?go=tab-activity) so the graph is right.")
        elif not with_flows and any(u["account_id"] in names_by_id and acct_id in (None, u["account_id"]) for u in activity.unexplained(acts)):
            st.caption("An import has money added or taken out that isn't on Activity. Answer on the [Activity tab](?go=tab-activity) so the graph is right.")


def dividend_box() -> None:
    """Overview: dividends by month or year, and which tickers paid them, of every account or the one picked in the sidebar."""
    acts = all_activity
    acts = acts[(acts["type"] == "dividend") & acts["account_id"].isin(accounts["id"])]
    if acts.empty:
        return
    import altair as alt

    with fold_box("Dividend income", "fold_div"):
        with st.container(horizontal=True, vertical_alignment="center"):
            by = st.segmented_control("Show dividends by", ["Months", "Years"], default="Months", key="div_by", required=True,
                                      label_visibility="collapsed") or "Months"
            st.space("stretch")
            recent = "Last 12 months"
            if by == "Months":
                years = [recent, *sorted({int(d[:4]) for d in acts["day"]} | {pd.Timestamp.now().year}, reverse=True)]
                if st.session_state.get("div_year", recent) not in years:
                    st.session_state["div_year"] = recent
                year_pick = st.selectbox("Year", years, key="div_year", label_visibility="collapsed", width=170)
        if picked_id is not None:
            acts = acts[acts["account_id"] == picked_id]
        year = year_pick if by == "Months" and year_pick != recent else None
        bars, payers = activity.dividend_income(acts, by, year)
        span = "All years" if by == "Years" else str(year or recent)
        if payers.empty:
            st.caption(f"{span}: no dividends" + ("." if picked_id is None else f" in {md_text(picked)}."))
            return
        st.markdown(amount_note(("" if picked_id is None else f"{picked} · ") + f"{span}: Dividends {{{{{money(payers['amount'].sum())}}}}}"), unsafe_allow_html=True)
        with st.container(key="div_row"):
            left, right = st.columns([2, 1])  # room for the Share bars
        hover = alt.ExprRef(activity.dividend_hover(bars, "Year" if by == "Years" else "Month"))
        base = alt.Chart(bars[["label", "amount"]].assign(text=bars["amount"].map(lambda v: f"${v:,.0f}" if v >= 0.5 else ""))).encode(
            x=alt.X("label:N", sort=list(bars["label"]), title=None, axis=alt.Axis(labelAngle=0, ticks=False, labelOverlap=True)),
            y=alt.Y("amount:Q", title=None, axis=alt.Axis(format="$,.0f", grid=True, gridOpacity=0.15, domain=False, ticks=False, tickCount=4)))
        marks = base.mark_bar(color="#2f86e8", cornerRadiusEnd=4, size=min(28, 280 // len(bars)), tooltip=hover)
        # currentColor takes the page's text color, as in sector_chart
        labels = base.mark_text(dy=-8, color="currentColor", opacity=0.75, tooltip=hover).encode(text="text:N")
        left.altair_chart((marks + labels).properties(height=240), width="stretch")
        right.dataframe(
            payers, hide_index=True, width="stretch", height=rows_height(len(payers), 6),
            column_config={"symbol": st.column_config.TextColumn("Top payers"),
                           "amount": st.column_config.NumberColumn("Dividends", format="dollar"),
                           "share": st.column_config.ProgressColumn(
                               "Share", format="%.1f%%", min_value=0, max_value=max(float(payers["share"].max()), 1.0), color="blue",
                               help="How much of these dividends the ticker paid. The bars compare the tickers: the top payer's is full.")})
        st.caption("The dividends on the [Activity tab](?go=tab-activity), by date. Interest isn't included.")


def show_sectors(holdings: pd.DataFrame, accts: pd.DataFrame, scope_label: str) -> None:
    help_note(f"What your holdings in {md_text(scope_label)} add up to by sector. Funds are split by their own sector mix; "
              "bonds, cash equivalents, crypto and commodities are their own rows. View only: no targets or trades.", "About Sectors")
    h = holdings[holdings["account_id"].isin(accts["id"])]
    if h.empty or h["value"].sum() <= 0:
        st.info("No holdings to show yet.")
        return
    need_any = sectors.looked_up(h)
    missing = sectors.symbols_needing_data(h)
    net = db.get_setting("use_internet", "1") == "1"
    days = int(float(db.get_setting("sector_auto_days", "30") or 0))
    today = f"{pd.Timestamp.now():%Y-%m-%d}"
    unknown = sectors.symbols_needing_data(h, include_empty=True)
    # What to fetch without a click: tickers never looked up (new holdings), and those whose own data is too old.
    todo = []
    tried = st.session_state.setdefault("sector_auto_done", {}).setdefault(today, set())  # once a day, even if Yahoo can't be reached
    if net:
        todo += [s for s in sectors.stale(need_any, days) if s not in tried]
        tried.update(todo)
    if net and missing and not st.session_state.get(f"sector_new_{','.join(missing)}"):
        st.session_state[f"sector_new_{','.join(missing)}"] = True
        todo += [s for s in missing if s not in todo]
    if todo:
        with st.spinner(f"Getting sector data for {count(len(todo), 'ticker')}..."):
            res = sectors.refresh(todo)
        if res["error"]:
            st.error(res["error"])
        unknown = sectors.symbols_needing_data(h, include_empty=True)
    ts = sectors.last_updated(need_any)
    if ts:
        t = pd.Timestamp(ts)
        st.caption(f"Sector data as of {t:%b} {t.day}, {t.hour % 12 or 12}:{t:%M} {t:%p} (Yahoo Finance). "
                   "New tickers are looked up automatically; **Refresh sector data** is in [⚙️ Settings > Market data](?go=settings-market-data--sector).")
    else:
        st.caption("No sector data saved yet. Use **Refresh sector data** in [⚙️ Settings > Market data](?go=settings-market-data--sector).")
    if unknown:
        st.info(f"{count(len(unknown), 'ticker')} count{'s' if len(unknown) == 1 else ''} as Unknown: " + ", ".join(unknown[:12])
                + (" ..." if len(unknown) > 12 else "") + ". **Refresh sector data** in [⚙️ Settings > Market data](?go=settings-market-data--sector) looks "
                f"{'it' if len(unknown) == 1 else 'them'} up again. A few, like some newer or specialty funds, may have no sector data on Yahoo at all.")
    expo = sectors.exposure(h, sectors.load_weights())
    summ = sectors.summary(expo)
    if "sector_chart_kind" not in st.session_state:
        st.session_state["sector_chart_kind"] = db.get_setting("sector_chart_kind", "Bars")
    kind = st.segmented_control(
        "Chart", ["Bars", "Pie"], key="sector_chart_kind",
        on_change=lambda: db.set_setting("sector_chart_kind", st.session_state["sector_chart_kind"] or "Bars"),
    ) or "Bars"
    with st.container():  # one place for the chart and the pie's caption: one element more or less above it closes the expander
        sector_chart(summ, kind)
    st.dataframe(sector_swatches(summ), hide_index=True, width="stretch", height="content", column_config={"Color": SWATCH, "Value": MONEY, "%": PCT})
    with st.expander("Full breakdown by ticker", key="sector_full_box"):
        total = expo["Value"].sum()
        full = expo.assign(**{"% of holdings": expo["Value"] / total * 100})
        names = list(summ["Sector"])
        key = f"sector_filter_{'all' if len(accts) != 1 else accts['id'].iloc[0]}"
        if key in st.session_state:  # a sector that's gone since, as its last holding was sold
            st.session_state[key] = [s for s in st.session_state[key] if s in names]
        only = st.multiselect("Sectors", names, key=key, placeholder="Filter by sector", label_visibility="collapsed")
        if only:
            full = full[full["Sector"].isin(only)].sort_values("Value", ascending=False)
            st.markdown(amount_note(f"{', '.join(only)}: {{{{{money(full['Value'].sum())}}}}} · "
                                    f"{{{{{full['% of holdings'].sum():.1f}%}}}} of holdings"), unsafe_allow_html=True)
        else:
            full = full.sort_values(["Sector", "Value"], ascending=[True, False])
        st.dataframe(sector_swatches(full), hide_index=True, width="stretch",
                     column_config={"Color": SWATCH, "Value": MONEY, "% of holdings": PCT})


def autosave_editor(data: pd.DataFrame, key_base: str, save, check=None, confirm_deletes: str | None = None,
                    faded: str | None = None, colored: tuple | None = None, *, row_id: str, **kwargs):
    """A data_editor that saves itself after each change (no Save button).

    `check(edited)` returns a reason the table can't be saved yet (e.g. a new row with no name), or None.
    `save(edited)` writes it and returns a short message. After saving the editor starts fresh from the database.
    With `confirm_deletes`, removing rows waits for a confirm click (used for accounts, which take holdings with them).
    `faded` is a read-only column to fade, so it doesn't look like one to fill in. `colored` is a list of read-only columns and
    a function that gives the style for each of its values.

    Streamlit keeps edits by row number, and drops them when a table that rows can be added to gets other data. So when the data
    changes under edits that aren't saved yet (a price refresh, an import, a renamed group), the table they were made in is read
    once more, and they're put onto the new data by `row_id`, a column that is different for every row (see core/edits.py).
    """
    ss = st.session_state
    ver_key, seen_key = f"{key_base}__ver", f"{key_base}__seen"

    def _key() -> str:
        return f"{key_base}__{ss.get(ver_key, 0)}"

    def _reset() -> None:
        ss[ver_key] = ss.get(ver_key, 0) + 1

    def _state(key: str) -> dict:
        s = ss.get(key) or {}
        return s if s.get("edited_rows") or s.get("added_rows") or s.get("deleted_rows") else {}

    def _draw(table: pd.DataFrame, key: str, kw: dict) -> pd.DataFrame:
        shown = table.style.set_properties(subset=[faded], color=faded_color()) if faded else table
        if colored:
            shown = table.style.map(colored[1], subset=colored[0])
        return st.data_editor(shown, key=key, **kw)

    key = _key()
    seen = ss.get(seen_key)  # the table as last drawn; `draft`: it has unsaved edits in it, moved from older data
    if seen and (seen["key"] != key or (seen["drawn"] and key not in ss)):
        seen = None  # saved or undone since, or it wasn't on the page
    if seen and (seen["draft"] or _state(key)) and not (seen["data"].equals(data) and seen["kwargs"] == kwargs):
        drawn, edited, labels = seen["drawn"], seen["table"], seen["labels"]
        if drawn:
            edited = _draw(seen["table"], key, seen["kwargs"])
            labels = edits.rows_left(labels, _state(key).get("deleted_rows"), len(edited))
            _reset()
            key = _key()
        table, labels, changed, lost = edits.merge(seen["data"], edited, labels, data, row_id)
        seen = ss[seen_key] = dict(key=key, data=data, table=table, labels=labels, kwargs=kwargs, draft=True, drawn=False) if changed else None
        if lost:
            ss["flash"] = ("warning", f"{count(len(lost), 'row')} you changed {'isn' if len(lost) == 1 else 'aren'}'t in the table any more, so those changes weren't saved.")
        if drawn:
            st.rerun()

    draft = bool(seen and seen["draft"])
    table, labels = (seen["table"], seen["labels"]) if draft else (data, list(range(len(data))))
    edited = _draw(table, key, kwargs)
    ss[seen_key] = dict(key=key, data=data, table=table, labels=labels, kwargs=kwargs, draft=draft, drawn=True)
    state = _state(key)
    if not state and not draft:
        return edited
    labels = edits.rows_left(labels, state.get("deleted_rows"), len(edited))
    if draft:
        edited = edited.set_axis(edits.index_for(labels, len(data)), axis=0)  # `save` can find a row's old values by its label

    problem = check(edited) if check else None
    if problem:
        st.warning(f"Not saved yet: {problem}", icon="⏳")
        st.button("Undo changes", key=f"{key}__undo", on_click=_reset)
        return edited
    removed = len(data) - sum(x is not None for x in labels)
    if confirm_deletes and removed:
        st.warning(confirm_deletes.format(n=removed, s="" if removed == 1 else "s", it="it" if removed == 1 else "them"), icon="⚠️")
        c1, c2, _ = st.columns([1, 1, 4])
        if c1.button("Yes, delete", key=f"{key}__yes", type="primary"):
            ss["saved_toast"] = save(edited)
            _reset()
            st.rerun()
        c2.button("Cancel", key=f"{key}__no", on_click=_reset)
        return edited
    ss["saved_toast"] = save(edited)
    _reset()
    st.rerun()


def _rename_in_targets(moved: dict[str, str]) -> None:
    """Unsaved targets follow a group that gets another name."""
    for k, seen in list(st.session_state.items()):
        if str(k).endswith("__seen") and seen and "Group" in seen["data"]:
            seen.update({part: seen[part].assign(Group=seen[part]["Group"].map(lambda g: moved.get(g, g))) for part in ("data", "table")})


# The columns of the Holdings table that can be hidden
HOLDING_COLUMNS = {"name": "Name", "price": "Price", "avg_cost": "Avg cost", "value": "Value", "dividends": "Dividends",
                   "realized": "Realized", "gain_text": "Total return", "pct_text": "Return %"}


def hidden_columns() -> list[str]:
    return [c for c in (db.get_setting("holdings_hidden", "") or "").split(",") if c in HOLDING_COLUMNS]


def _save_column(col: str) -> None:
    hidden = [c for c in hidden_columns() if c != col]
    db.set_setting("holdings_hidden", ",".join(hidden if st.session_state[f"hold_col_{col}"] else [*hidden, col]))


def _few(names: list[str]) -> str:
    return ", ".join(names[:5]) + (" and more" if len(names) > 5 else "")


def rows_height(rows: int, most: int) -> int | str:
    """The height for a table rows can be added to: all of them, or `most` rows (and scrolling) when there are more."""
    if rows <= most:
        return "content"
    row = 2.1875 * FONT_SIZES.get(db.get_setting("font_size", "Default"), 16)  # Streamlit's row height, for the text size
    return round((most + 1) * row) + 2  # and the header


def _blank(series: pd.Series) -> pd.Series:
    return series.isna() | series.astype(str).str.strip().eq("")


def _listed_twice(symbols: pd.Series) -> str | None:
    """Why a table can't be saved when a ticker is in it twice, or None. CASH rows can repeat: they add up."""
    s = symbols.fillna("").astype(str).str.strip().str.upper()
    dup = s[s.duplicated() & s.ne("") & ~s.map(db.is_cash_symbol)]
    return f"{dup.iloc[0]} is in the table twice. Combine the rows, or remove one." if len(dup) else None


def _set_cash_to_add(account_id: int, amount: float) -> None:
    amount = math.ceil(amount * 100 - 1e-6) / 100  # up to the next cent: a fraction less would end just outside the threshold
    st.session_state[f"dep_{account_id}"] = st.session_state.setdefault("cash_to_add", {})[account_id] = amount


def show_cash_needed(a, cur: pd.Series, tg: dict, threshold: float, prices: dict | None = None) -> None:
    """Buy-only helper: how much cash would reach the targets without selling. `prices` by line: the buys are in whole shares."""
    need = cash_needed(cur, tg, threshold)
    exact, band, blocked = need["exact"], need["in_band"], need["blocked"]
    if band is not None and band > 0.005:
        band = cash_that_works(cur, tg, threshold, band, min_trade, prices)
    with st.container(border=True, gap="xsmall"):
        st.markdown("**Cash needed to rebalance without selling**")
        if blocked:
            names = ", ".join(blocked[:6]) + (f" and {len(blocked) - 6} more" if len(blocked) > 6 else "")
            st.caption(f"{names} {'has' if len(blocked) == 1 else 'have'} a 0% target, so the targets "
                       "can't be hit exactly without selling. The number below gets everything within the drift threshold.")
        rows = [] if blocked else [("Hit every target exactly", exact)]
        rows.append((f"Get everything within ±{threshold:g} pts", band))
        for label, amt in rows:
            if amt is None:
                st.markdown(f"{label}: **not possible**. A 0% target can't get within 0 pts without selling. Raise the "
                            "drift threshold in [⚙️ Settings > Rebalancing](?go=settings-rebalancing--drift).")
            elif amt > 0.005:
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.markdown(f"{label}: **\\{money(amt)}**", width="content")
                    st.button("Use this amount", key=f"use_{a.id}_{label}", on_click=_set_cash_to_add,
                              args=(a.id, amt), help="Puts this amount in Cash to add for this account.")
            else:
                st.markdown(f"{label}: no cash needed")


BUY_BG, SELL_BG = "rgba(34, 197, 94, 0.18)", "rgba(239, 68, 68, 0.18)"


def _trade_row_style(row: pd.Series) -> list[str]:
    bg = BUY_BG if row["Action"] == "BUY" else SELL_BG
    fg = by_theme("#15803d", "#4ade80") if row["Action"] == "BUY" else by_theme("#b91c1c", "#fca5a5")
    return [f"background-color: {bg}; color: {fg}; font-weight: 600" if col in ("Action", "Amount ($)")
            else f"background-color: {bg}" for col in row.index]


def show_trades(trades: pd.DataFrame, show_gain: bool = True, whole_shares: bool = False) -> None:
    """One account's trades, with buys tinted green and sells tinted red. Est. gain is hidden where it can't apply.

    The account and its tax type are in the heading above, so those columns are only in the CSV download."""
    t = trades.drop(columns=["Account", "Tax"])
    if not show_gain:
        t = t.drop(columns=["Est. gain ($)"])
    def _signed(x: float) -> str:
        return f"{'−' if x < 0 else ''}${abs(x):,.2f}"

    fmt = {"Amount ($)": _signed, "Price": summary.price_text, "Est. gain ($)": _signed, "Est. shares": lambda x: summary.shares_text(x, whole_shares)}
    styled = (
        t.style.apply(_trade_row_style, axis=1)
        .format({k: v for k, v in fmt.items() if k in t.columns}, na_rep="")
    )
    st.dataframe(styled, hide_index=True, width="stretch")


def short_day(day: str) -> str:
    """Dec 22, or Dec 22, 2025 in another year"""
    t = pd.Timestamp(day)
    return f"{t:%b} {t.day}" + ("" if t.year == pd.Timestamp.now().year else f", {t.year}")


def show_newer_trades(trades: list[dict], updated: str) -> None:
    """Rebalance: buys and sells on the Activity tab from after the account's shares were last updated."""
    listed = [f"{'bought' if t['type'] == 'buy' else 'sold'} {t['symbol']} {short_day(t['day'])}" for t in trades]
    listed = list(dict.fromkeys(listed))
    more = f" and {len(listed) - 4} more" if len(listed) > 4 else ""
    st.warning(md_text(f"The Activity tab has newer trades than these holdings, which were updated {short_day(updated)}: {', '.join(listed[:4])}{more}. ")
               + "If your shares don't include them yet, the suggestions here can be wrong. Import a new holdings file, or change the shares on the "
                 "[Holdings tab](?go=tab-holdings), before you place any trades.")


def show_wash_sale(w: dict, selling: bool) -> None:
    """Warn, in both accounts, that one is told to buy what the other sells at a loss."""
    sym, loss = w["symbol"], money(w["loss"])
    what = (f"this sells {sym} at an estimated loss of {loss}, and {w['buyer']} is told to buy {sym}" if selling else
            f"this buys {sym}, and {w['seller']} is told to sell it at an estimated loss of {loss}")
    effect = ("Because the buy is in an IRA, that loss could be gone for good: it can't be deducted, and it isn't added to the "
              "cost of the new shares." if w["roth"] else
              "You couldn't deduct that loss now: it would be added to the cost of the new shares instead.")
    text = (f"**Possible wash sale:** {what}. {effect} The rule covers buys within 30 days before or after the sale. "
            f"To avoid it, buy a different fund in {w['buyer']}, or don't place both trades.")
    (st.error if w["roth"] else st.warning)(text.replace("$", "\\$"), icon="⚠️")


WASH_LIMITS = ("This compares the trades suggested here, and the buys and sells on the Activity tab from the last 30 days. It can't see trades that "
               "aren't there, reinvested dividends, or similar funds with another ticker, which may count too. General information, not tax advice.")


def show_wash_sale_placed(w: dict) -> str:
    """Warn that a suggested trade could make a wash sale with one that was already placed, and return the note for that trade."""
    sym, d = w["symbol"], pd.Timestamp(w["day"])
    on = f"{d:%b} {d.day}"
    where = f"in {w['other']} on {on}" if w["other"] != w["account"] else f"here on {on}"
    if w["action"] == "BUY" and w["loss"] is None:
        st.caption(md_text(f"You sold {sym} {where}, and that sell has no realized gain on the Activity tab. If it was at a loss, buying "
                           "it now could be a wash sale."))
        return f"Sold {on} in {w['other']}: could be a wash sale if that was at a loss."
    what = (f"this buys {sym}, and you sold it at a loss of {money(w['loss'])} {where}" if w["action"] == "BUY" else
            f"this sells {sym} at an estimated loss of {money(w['loss'])}, and you bought it {where}")
    effect = ("Because the buy is in an IRA, some or all of that loss could be gone for good: it can't be deducted, and it isn't added "
              "to the cost of the new shares." if w["roth"] else
              "You might not be able to deduct some or all of that loss now: it would be added to the cost of the new shares instead.")
    after = d + pd.Timedelta(days=31)
    tip = f"To avoid it, wait until {after:%b} {after.day}" + (f" to buy {sym}, or buy a different fund." if w["action"] == "BUY" else " to sell.")
    (st.error if w["roth"] else st.warning)(f"**Possible wash sale:** {md_text(what)}. {effect} {tip}", icon="⚠️")
    return f"Possible wash sale: {'sold' if w['action'] == 'BUY' else 'bought'} {on} in {w['other']}."


# ---------------- sidebar ----------------
accounts = db.accounts_df()
active = accounts[accounts["excluded"] == 0]
excluded = accounts[accounts["excluded"] == 1]

use_internet = db.get_setting("use_internet", "1") == "1"
threshold = float(db.get_setting("drift_threshold", "5"))
min_trade = float(db.get_setting("min_trade", "25"))
min_holding = float(db.get_setting("min_holding", "0") or 0)
ALL = "All accounts"  # the first choice in the sidebar's account list
NET_OFF = "Internet lookups are turned off in [Settings > Market data](?go=settings-market-data--internet)."

MODES = ["Full rebalance", "Buy only (no sells)"]


def _flag(key: str, default: str = "0") -> bool:
    return db.get_setting(key, default) == "1"


def _cfg_widget_value(key: str, default):
    """Seed a settings widget once from the database (avoids the 'enter it twice' problem)."""
    k = f"cfg_{key}"
    if k not in st.session_state:
        st.session_state[k] = default
    return k


def _save_cfg(key: str, kind: str = "str") -> None:
    v = st.session_state[f"cfg_{key}"]
    if kind == "bool":
        v = "1" if v else "0"
    db.set_setting(key, v)
    if key in _CFG_HIGHLIGHT:
        _hl_clear(_CFG_HIGHLIGHT[key])
    st.session_state["settings_changed"] = True  # redraw the page behind the dialog


def _close_settings() -> None:
    st.session_state["settings_open"] = False
    st.session_state.pop("update_confirm", None)
    st.session_state.pop("settings_hl", None)


# Settings links in messages: [text](#<slug>). Each slug opens Settings at a section and highlights one
# setting there until it is changed, another section is picked, or Settings closes.
SETTINGS_LINKS = {
    "settings": (None, None),
    "settings-accounts": ("Accounts", "accounts"),
    "settings-accounts--pending": ("Accounts", "pending"),
    "settings-accounts--goals": ("Accounts", "goals"),
    "settings-import": ("Import", "import"),
    "settings-groups": ("Groups", "groups"),
    "settings-market-data": ("Market data", None),
    "settings-market-data--sector": ("Market data", "sector"),
    "settings-market-data--internet": ("Market data", "internet"),
    "settings-rebalancing": ("Rebalancing", None),
    "settings-rebalancing--drift": ("Rebalancing", "drift"),
    "settings-rebalancing--min-holding": ("Rebalancing", "min_holding"),
    "settings-profiles": ("Profiles", None),
    "settings-backup": ("Backup", "restore"),
    "settings-backup--auto": ("Backup", "auto_backup"),
    "settings-about": ("About", None),
}
_CFG_HIGHLIGHT = {"drift_threshold": "drift", "min_holding": "min_holding", "use_internet": "internet",
                  "auto_backup": "auto_backup", "backup_folder": "auto_backup"}


def _open_settings_link(slug: str) -> None:
    section, target = SETTINGS_LINKS[slug]
    st.session_state["settings_open"] = True
    if section:
        st.session_state["settings_section"] = section
    if target:
        st.session_state["settings_hl"] = target
    else:
        st.session_state.pop("settings_hl", None)


# Fallback for Settings links when the page script is blocked (e.g. Brave Shields): the link's
# ?go=settings-... address reloads the page and this opens Settings there instead.
if st.query_params.get("go") in SETTINGS_LINKS:
    _open_settings_link(st.query_params["go"])
    del st.query_params["go"]
TAB_LINKS = {"tab-holdings": "Holdings", "tab-rebalance": "Rebalance", "tab-activity": "Activity", "tab-targets": "Targets"}
if st.query_params.get("go") in TAB_LINKS:  # the same fallback for links to a main tab
    st.session_state["_start_tab"] = TAB_LINKS[st.query_params["go"]]
    del st.query_params["go"]


def _hl_clear(target: str) -> None:
    if st.session_state.get("settings_hl") == target:
        del st.session_state["settings_hl"]


def _hl(target: str):
    """A container for a setting that a Settings link can point at; outlined while it is the link's target."""
    return st.container(key=f"hl_{target}")


def _hl_css() -> None:
    """Outline the setting a Settings link pointed at (drawn once at the top of the dialog)."""
    target = st.session_state.get("settings_hl")
    if target:
        c = _primary_color()
        st.markdown(f"<style>.st-key-hl_{target} {{ outline: 2px solid {c}; outline-offset: .4rem; "
                    f"border-radius: .4rem; background: {c}1a; box-shadow: 0 0 0 .4rem {c}1a; }}</style>",
                    unsafe_allow_html=True)


SETTINGS_SECTIONS = ["Accounts", "Import", "Groups", "Rebalancing", "Market data", "Profiles", "Appearance", "Backup", "About"]
SETTINGS_DIVIDERS = ("Rebalancing", "Profiles", "About")  # a faint line above these: your portfolio | trades and prices | app-wide | about


def _doc_path(name: str) -> Path | None:
    """README.md / CHANGELOG.md sit one level above the app folder (portable build), or beside the app folder (source)."""
    for p in (APP_DIR.parent / name, APP_DIR / name):
        if p.is_file():
            return p
    return None


def latest_changes() -> tuple[str, str]:
    """(heading, bullet list) of the newest section in CHANGELOG.md, for the About tab."""
    p = _doc_path("CHANGELOG.md")
    if p is None:
        return "", ""
    head, lines = "", []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## "):
            if head:
                break
            head = line[3:].strip()
        elif head and line.strip():
            lines.append(line)
    return head, "\n".join(lines)


def _pkg_version(name: str) -> str:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version(name)
    except PackageNotFoundError:
        return "not installed"


def _ungrouped_tickers() -> list[str]:
    """Tickers you hold that have no group yet (they're left out of group targets)."""
    sg = db.symbol_groups_df()
    return sorted(sg.loc[sg["group"].isna(), "symbol"])


def setup_steps() -> list[dict]:
    """Each step: key, label, done, optional, next (what to do, with a link)."""
    h = db.holdings_df()
    pend = db.pending_df()
    need_groups = _ungrouped_tickers()
    no_targets = []
    for a in active.itertuples():
        scope = db.account_scope(int(a.id))
        t = (db.get_ticker_targets if a.target_by == "ticker" else db.get_targets)(scope)
        if not adds_up(sum(t.values())):
            no_targets.append(a.name)
    acc_link = "[⚙️ Settings > Accounts](?go=settings-accounts)"
    steps = [
        dict(key="import", label="Import holdings", done=len(h) > 0 or not pend.empty, optional=False,
             next="Import a holdings file in [⚙️ Settings > Import](?go=settings-import): the first import creates "
                  f"your accounts. Or add accounts by hand in {acc_link} and type holdings on the Holdings tab.",
             done_text="Your holdings are in. Import a newer file any time in [⚙️ Settings > Import](?go=settings-import), "
                       "or edit holdings on the Holdings tab.",
             later_text="Import a holdings file in [⚙️ Settings > Import](?go=settings-import)."),
        dict(key="check", label="Check accounts", optional=False,
             done=not accounts.empty and pend.empty and db.get_setting("accounts_checked", "1") != "0",
             next=(f"Choose an account for the {count(len(pend), 'imported holding')} waiting in "
                   "[⚙️ Settings > Accounts](?go=settings-accounts--pending)." if len(pend) else
                   f"Make sure each account's name and type (Taxable, Traditional IRA or Roth) are right in {acc_link}. "
                   "Types from an import are guessed from the name."),
             done_text=f"Your accounts are checked. Change a name or type any time in {acc_link}.",
             later_text="After your first import, check each account's name and type (Taxable, Traditional IRA or Roth) in "
                        f"{acc_link}, and choose an account for any holdings left waiting."),
        dict(key="groups", label="Assign groups", done=len(h) > 0 and not need_groups, optional=False,
             next=f"Give your {count(len(need_groups), 'ungrouped ticker')} a group in [⚙️ Settings > Groups](?go=settings-groups). "
                  "Suggest groups can do most of it.",
             done_text="Every ticker you hold has a group. Change them any time in [⚙️ Settings > Groups](?go=settings-groups).",
             later_text="Once your holdings are in, give each ticker a group in [⚙️ Settings > Groups](?go=settings-groups). "
                        "Suggest groups can do most of it."),
        dict(key="targets", label="Set targets", done=bool(len(active)) and not no_targets, optional=False,
             next="Set target percentages that add up to 100% for " + (", ".join(md_text(x) for x in no_targets) or "each account")
                  + " on the [Targets tab](?go=tab-targets).",
             done_text="Every account has targets that add up to 100%. Adjust them on the [Targets tab](?go=tab-targets).",
             later_text="Set target percentages that add up to 100% for each account on the [Targets tab](?go=tab-targets)."),
        dict(key="activity", label="Add activity (optional)", done=activity.any_entries(), optional=True, next="",
             done_text="Your deposits, withdrawals, dividends and trades are on the [Activity tab](?go=tab-activity).",
             later_text="Record deposits, withdrawals, dividends and trades on the [Activity tab](?go=tab-activity), or import them in "
                        "[⚙️ Settings > Import](?go=settings-import). Then the Value over time graph can show what your investments did "
                        "without the money you added, and Total return includes dividends and shares you sold. Everything else works without it."),
    ]
    return steps


def _settings_nav_css() -> None:
    st.markdown("""<style>
    /* Settings: the left-hand section list looks like a menu, not a set of radio buttons */
    .st-key-settings_nav [data-testid="stRadio"] [role="radiogroup"] { gap: 0.15rem; flex-direction: column; }
    .st-key-settings_nav [data-testid="stRadio"] [role="radiogroup"] > * { align-self: stretch; }
    .st-key-settings_nav [data-testid="stRadio"] label {
        width: 100%; margin: 0; padding: 0.45rem 0.75rem; border-radius: 0.5rem; cursor: pointer;
    }
    .st-key-settings_nav [data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"]) {
        display: none;  /* the circle */
    }
    .st-key-settings_nav [data-testid="stRadio"] label:hover { background: rgba(128, 128, 128, 0.12); }
    .st-key-settings_nav [data-testid="stRadioOption"][data-selected="true"],
    .st-key-settings_nav [data-testid="stRadio"] label:has(input:checked) {
        background: rgba(128, 128, 128, 0.22); font-weight: 600;
    }
    .st-key-settings_nav { border-right: 1px solid rgba(128, 128, 128, 0.28); padding-right: 0.75rem; min-height: 100%; }
    @media (max-width: 1050px) and (min-width: 641px) {  /* a narrow window: the list only takes the room it needs */
        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-settings_nav) { gap: 1rem; }
        [data-testid="stColumn"]:has(.st-key-settings_nav) { flex: 0 0 auto; width: 8.5rem; min-width: 0; }
    }
    </style>""", unsafe_allow_html=True)
    rules = "".join(
        f'.st-key-settings_nav [role="radiogroup"] > :nth-child({SETTINGS_SECTIONS.index(n) + 1}) '
        "{ margin-top: 0.9rem; position: relative; }"
        f'.st-key-settings_nav [role="radiogroup"] > :nth-child({SETTINGS_SECTIONS.index(n) + 1})::before '
        '{ content: ""; position: absolute; left: 0.75rem; right: 0.75rem; top: -0.5rem; '
        "border-top: 1px solid rgba(128, 128, 128, 0.25); }"
        for n in SETTINGS_DIVIDERS)
    st.markdown(f"<style>{rules}</style>", unsafe_allow_html=True)


def _settings_accounts() -> None:
    settings_heading(
        "Accounts",
        "Tax type labels every trade as Taxable, Traditional or Roth.\n\nTick **Not rebalanced** to keep an account out of rebalancing "
        "(it still shows on Overview and Holdings). Savings goals are set in the table below.\n\nCash is uninvested cash: Overview's "
        "total includes it, but rebalancing and targets don't; choose how much to put in under Cash to add in the sidebar."
    )
    a_df = db.accounts_df()  # not the page's `accounts`, which can be older: saving deletes accounts that aren't in the table
    if a_df.empty:
        st.warning("**Add an account to get started.** Type its name in the empty row below, then pick its tax type.")
    a_df["excluded"] = a_df["excluded"].astype(bool)
    a_df["whole_shares"] = a_df["whole_shares"].astype(bool)
    a_df["goal_date"] = pd.to_datetime(a_df["goal_date"], errors="coerce")
    def _check_accts(e: pd.DataFrame) -> str | None:
        if _blank(e["name"]).any():
            return "give the new account a name."
        if e["name"].astype(str).str.strip().str.lower().duplicated().any():
            return "two accounts have the same name."
        last4 = [x for x in map(normalize_last4, e["number"]) if x]
        twice = next((x for x in last4 if last4.count(x) > 1), None)
        if twice:
            return f"two accounts end in {twice}, so an import couldn't tell them apart. Clear one of them: that account is then found by its name."
        return None

    def _save_accts(e: pd.DataFrame) -> str:
        _hl_clear("accounts")
        db.save_accounts(e)
        return "Accounts saved."

    with _hl("accounts"):
        autosave_editor(
            a_df, "acct_edit", _save_accts, _check_accts, row_id="id",
            confirm_deletes="Delete {n} account{s}, with the holdings in {it}? This can't be undone "
                            "(except from a backup in [⚙️ Settings > Backup](?go=settings-backup)).",
            num_rows="dynamic", hide_index=True, width="stretch",
            column_order=["name", "number", "tax_type", "excluded", "whole_shares", "cash"],
            column_config={
                "name": st.column_config.TextColumn("Name", required=True),
                "number": st.column_config.TextColumn("Last 4", help="Last 4 digits of the account number. Optional: "
                                                       "it helps imports match rows to this account."),
                "tax_type": st.column_config.SelectboxColumn("Tax type", options=list(db.TAX_TYPES), format_func=str.title, required=True, default="taxable",
                                                                  help="Traditional is for a Traditional, rollover or other pre-tax IRA."),
                "excluded": st.column_config.CheckboxColumn("Not rebalanced", default=False,
                                                         help="Never rebalanced: no targets, trades or Cash to add."),
                "whole_shares": st.column_config.CheckboxColumn("Whole shares", default=False,
                                                                help="For a broker without fractional shares: suggested trades are in whole shares. "
                                                                     "Coins can still be split."),
                "cash": st.column_config.NumberColumn("Cash", min_value=0.0, format="dollar", default=0.0),
            },
        )
    st.caption("Changes save automatically. Removing an account asks first, because its holdings are deleted too.")
    _goals_table()
    if db.get_setting("accounts_checked", "1") == "0" and not accounts.empty and db.pending_df().empty:
        st.info("Getting started: check each account's name and type above, then confirm.")
        st.button("Accounts look right", key="acct_ok", on_click=_accounts_checked)
    _pending_panel()
    _links_panel()


def _goals_table() -> None:
    """Savings goals: one row per account; entering a goal amount makes the account a savings goal."""
    if accounts.empty:
        return
    about = ("Enter a goal amount to track an account as a savings goal on the Overview tab. "
             "The name and date are optional; with a date it shows how much to save each month.")
    st.markdown("**Savings goals**", help=None if show_help() else about)
    if show_help():
        st.caption(about)
    g = accounts[["id", "name", "goal_name", "goal_amount", "goal_date"]].copy()
    g["goal_date"] = pd.to_datetime(g["goal_date"], errors="coerce")

    def _save_goals(e: pd.DataFrame) -> str:
        _hl_clear("goals")
        db.save_goals(e)
        return "Goals saved."

    with _hl("goals"):
        autosave_editor(
            g, "goal_edit", _save_goals, None, row_id="id",
            hide_index=True, width="stretch", num_rows="fixed",
            column_order=["name", "goal_name", "goal_amount", "goal_date"],
            disabled=["name"],
            column_config={
                "name": st.column_config.TextColumn("Account"),
                "goal_name": st.column_config.TextColumn("Goal name", help="Optional, e.g. House down payment."),
                "goal_amount": st.column_config.NumberColumn("Goal amount", min_value=0.0, format="dollar",
                                                            help="Enter an amount to show this account as a savings goal."),
                "goal_date": st.column_config.DateColumn("Goal date", help="Optional. Shows the monthly saving needed."),
            },
        )


LEAVE, DELETE, MIXED = autoimport.RESERVED


def _accounts_checked() -> None:
    db.set_setting("accounts_checked", "1")


def _pending_plan_options(p: pd.DataFrame) -> tuple[dict, dict, dict]:
    """Choices for held rows: {option label: account id | new-account key | 'delete' | None},
    the suggested new accounts {key: row}, and each row's suggested option."""
    acc = db.accounts_df()
    keys = [autoimport.row_key(*autoimport.label_parts(x)) for x in p["source"]]
    cand = autoimport.new_accounts(keys)
    new = {f"{r['key'][0] or ''}|{r['key'][1] or ''}": r for r in cand.to_dict("records")}
    opts = {LEAVE: None}
    for n, i in zip(acc["name"], acc["id"]):
        label = str(n)
        if label.lower() in {r.lower() for r in autoimport.RESERVED} or label.startswith("＋ Create"):
            label = f"{label} (account)"  # never mistaken for Leave waiting, Delete or Mixed
        opts[label] = int(i)
    for k, r in new.items():
        opts[f'＋ Create "{r["name"]}"'] = k
    opts[DELETE] = "delete"
    by_key = {r["key"]: f'＋ Create "{r["name"]}"' for r in new.values()}
    suggest = {}
    for row, k in zip(p.to_dict("records"), keys):
        k = autoimport.fold_key(k, list(by_key)) if k not in by_key else k
        suggest[autoimport.pending_key(row)] = by_key.get(k, LEAVE)
    return opts, new, suggest


def _pending_panel() -> None:
    """Imported rows that matched no account: sort them into accounts (new or existing) in one step."""
    p = db.pending_df()
    if p.empty:
        _hl_clear("pending")
        return
    st.divider()
    with _hl("pending"):
        st.warning(f"**{count(len(p), 'imported holding')} {'has' if len(p) == 1 else 'have'} no account yet.** {'It isn' if len(p) == 1 else 'They aren'}'t counted anywhere until "
                   f"you choose where {'it goes' if len(p) == 1 else 'they go'}. Unsorted ones keep waiting.")
        opts, new, suggest = _pending_plan_options(p)
        ss = st.session_state
        dest = ss.setdefault("pend_dest", {})  # pending_key -> option, so a choice can't move to another row
        rk = {int(r["id"]): autoimport.pending_key(r) for r in p.to_dict("records")}
        sig = abs(hash(tuple(sorted(rk.values())))) % 10**8  # the rows on screen: editors restart when they change
        for rid in list(dest):  # forget rows that are gone, and options that no longer exist
            if rid not in suggest or dest[rid] not in opts:
                dest.pop(rid)
        for rid, s_ in suggest.items():
            dest.setdefault(rid, s_)
        ver = ss.get("pending_ver", 0)
        bump = lambda: ss.update(pending_ver=ss.get("pending_ver", 0) + 1)  # noqa: E731

        top = st.container(horizontal=True, gap="small", vertical_alignment="center")
        has_src = p["source"].notna()
        views = ["By account", "By ticker"] if has_src.any() else ["By ticker"]
        view = top.segmented_control("Sort", views, default=views[0], key="pending_view", label_visibility="collapsed",
                                     on_change=bump) or views[0]
        with top.popover("＋ New account"):
            with st.form("pending_new_acct", clear_on_submit=True, border=False):
                nm = st.text_input("Account name")
                tt = st.selectbox("Type", list(db.TAX_TYPES), format_func=str.title)
                l4 = st.text_input("Last 4 (optional)", max_chars=4)
                if st.form_submit_button("Add account", type="primary"):
                    taken = {str(n).strip().lower() for n in db.accounts_df()["name"]}
                    if not nm.strip():
                        st.error("Enter a name.")
                    elif nm.strip().lower() in taken:
                        st.error("You already have an account with that name.")
                    elif normalize_last4(l4) and normalize_last4(l4) in set(map(normalize_last4, db.accounts_df()["number"])):
                        st.error("You already have an account with that last 4.")
                    else:
                        db.add_account(nm.strip(), autoimport.normalize_last4(l4) if l4.strip() else None, tt)
                        ss["flash"] = ("success", f"Added {nm.strip()}. Pick it under Goes to.")
                        ss["settings_changed"] = True
                        bump()
                        st.rerun()
        names = list(opts)
        p = p.assign(source=p["source"].fillna(""))

        if view == "By account":
            grp = p[p["source"] != ""].groupby("source", sort=False)
            rows = []
            for src, g in grp:
                vals = {dest[rk[int(i)]] for i in g["id"]}
                rows.append({"source": src, "n": len(g), "value": float(g["value"].sum()),
                             "dest": vals.pop() if len(vals) == 1 else MIXED})
            view_df = pd.DataFrame(rows, columns=["source", "n", "value", "dest"])
            ed = st.data_editor(
                view_df, hide_index=True, width="stretch", key=f"pending_acct_{ver}_{sig}",
                disabled=["source", "n", "value"],
                column_config={"source": st.column_config.TextColumn("Account in the file"),
                               "n": st.column_config.NumberColumn("Holdings", width="small"),
                               "value": st.column_config.NumberColumn("Value", format="dollar"),
                               "dest": st.column_config.SelectboxColumn("Goes to", options=[*names, MIXED], required=True,
                                                                        help="An account you have, a new one, or leave them waiting.")})
            for src, d in zip(ed["source"], ed["dest"]):
                if d != MIXED:
                    for rid in p.loc[p["source"] == src, "id"]:
                        dest[rk[int(rid)]] = d
            n_none = int((p["source"] == "").sum())
            if n_none:
                st.caption(f"{count(n_none, 'holding')} came with no account name. Sort {'it' if n_none == 1 else 'them'} under **By ticker**.")
        else:
            flt = st.text_input("Filter tickers", key="pending_filter", placeholder="Filter tickers",
                                label_visibility="collapsed").strip().upper()
            shown = p[p["symbol"].str.upper().str.contains(flt, regex=False)] if flt else p
            all_on = ss.get("pending_all_ver") == ver
            view_df = shown.assign(pick=all_on, dest=[dest[rk[int(i)]] for i in shown["id"]])[
                ["pick", "symbol", "shares", "value", "source", "dest"]]
            ed = st.data_editor(
                view_df, hide_index=True, width="stretch", key=f"pending_rows_{ver}_{sig}_{flt}",
                disabled=["symbol", "shares", "value", "source"],
                column_config={"pick": st.column_config.CheckboxColumn("Select", width="small"),
                               "symbol": "Ticker", "shares": "Shares",
                               "value": st.column_config.NumberColumn("Value", format="dollar"),
                               "source": st.column_config.TextColumn("Account in the file", help="How the file named the account, if it did."),
                               "dest": st.column_config.SelectboxColumn("Goes to", options=names, required=True)})
            for rid, d in zip(shown["id"], ed["dest"]):
                dest[rk[int(rid)]] = d
            picked = [int(i) for i in shown.loc[ed["pick"].values, "id"]]
            bar = st.container(horizontal=True, gap="small", vertical_alignment="bottom")
            bar.button("Select all shown", key="pending_all",
                       on_click=lambda: ss.update(pending_ver=ver + 1, pending_all_ver=ver + 1))
            to = bar.selectbox("Set selected to", names, index=None, placeholder="Choose where they go",
                               key="pending_set_to", width=260)
            # Callbacks, not st.rerun(): only the dialog reruns, so the list keeps its place
            def _set_picked(rows=tuple(picked), to=to):
                for rid in rows:
                    dest[rk[rid]] = to
                bump()

            def _del_picked(rows=tuple(picked)):
                # No settings_changed here: it reruns the whole page and the dialog jumps to the top.
                # Waiting rows count nowhere, and closing Settings refreshes the page anyway.
                db.delete_pending(list(rows))
                bump()
            bar.button(f"Set {len(picked) or ''} selected".replace("  ", " "), disabled=not (picked and to),
                       key="pending_set", on_click=_set_picked)
            bar.button("Delete selected", disabled=not picked, key="pending_del", on_click=_del_picked)

        # New accounts chosen anywhere above: check their names and types before they're made
        used_new = [k for k in new if any(opts.get(d) == k for d in dest.values())]
        typed = ss.setdefault("pend_new_typed", {})  # names and types typed here, kept while the list changes
        final_new = {}
        if used_new:
            st.markdown(f"**{'Account' if len(used_new) == 1 else 'Accounts'} to create**")
            st.caption("Check each name and type (Taxable, Traditional IRA or Roth). The type is guessed from the name; trades are labeled by it.")
            nd = pd.DataFrame([{"key": k, "name": typed.get(k, {}).get("name", new[k]["name"]), "number": new[k]["number"],
                                "tax_type": typed.get(k, {}).get("tax_type", new[k]["tax_type"])} for k in used_new])
            nsig = abs(hash(tuple(used_new))) % 10**8
            ned = st.data_editor(
                nd[["name", "number", "tax_type"]], hide_index=True, width="stretch", key=f"pending_new_{ver}_{nsig}",
                disabled=["number"],
                column_config={"name": st.column_config.TextColumn("Account name"),
                               "number": st.column_config.TextColumn("Last 4"),
                               "tax_type": st.column_config.SelectboxColumn("Type", options=list(db.TAX_TYPES), format_func=str.title, required=True)})
            for k, nm, num, tt in zip(nd["key"], ned["name"], ned["number"], ned["tax_type"]):
                nm = "" if nm is None or (isinstance(nm, float) and pd.isna(nm)) else str(nm)
                typed[k] = {"name": nm, "tax_type": tt}
                final_new[k] = {"name": nm, "number": num, "tax_type": tt}

        plan = {rid: opts[dest[k]] for rid, k in rk.items() if opts.get(dest.get(k)) is not None}
        n_move = sum(1 for v in plan.values() if v != "delete")
        n_del = sum(1 for v in plan.values() if v == "delete")
        problems = autoimport.new_account_problems(final_new, db.accounts_df()["name"])
        for msg_ in problems:
            st.error(msg_)
        add_to = {}
        overlap = db.pending_overlap(plan)
        if overlap:
            acc_names = dict(zip(db.accounts_df()["id"], db.accounts_df()["name"]))
            fresh = db.last_import_accounts()
            ADD, REPL = "Add to what's there", "Replace it"
            st.info("Some accounts already hold what you're moving in. Choose for each one. Add when this is a "
                    "second part of the same import; Replace when it's a newer copy of what the account holds.")
            for a, t in overlap.items():
                add_to[a] = st.radio(f"{acc_names.get(a, a)}: {', '.join(t)}", [ADD, REPL],
                                     index=0 if a in fresh else 1, key=f"pending_overlap_{a}_{sig}",
                                     horizontal=True) == ADD
        label = " and ".join(x for x in [
            f"create {count(len(final_new), 'account')}" if final_new else "",
            f"move {count(n_move, 'holding')}" if n_move else "",
            f"delete {n_del}" if n_del else ""] if x) or "Move"
        if st.button(label[:1].upper() + label[1:], type="primary", disabled=not plan or bool(problems), key="pending_apply"):
            # A whole name from the file sent to one account is remembered for the next import
            remember = {}
            for src, g in p[p["source"] != ""].groupby("source"):
                ds = {plan.get(int(i)) for i in g["id"]}
                if len(ds) == 1 and None not in ds and "delete" not in ds:
                    remember[src] = ds.pop()
            res = db.apply_pending_plan(plan, final_new, remember, f"{pd.Timestamp.now():%b} {pd.Timestamp.now().day}",
                                        add_to_existing=add_to)
            ss["pend_dest"], ss["pend_new_typed"] = {}, {}
            bump()
            left = len(db.pending_df())
            msg = ((f"Created {', '.join(res['created'])}. " if res["created"] else "")
                   + (f"Moved {count(res['moved'], 'holding')}. " if res["moved"] else "")
                   + (f"Deleted {res['deleted']}. " if res["deleted"] else "")
                   + (f"{left} still waiting." if left else ""))
            if remember:
                msg += f" Next time, {count(len(remember), 'name')} from your file {'goes straight to its account' if len(remember) == 1 else 'go straight to their accounts'}."
            ss["flash"] = ("success", msg.strip())
            ss["settings_changed"] = True
            st.rerun()


def _links_panel() -> None:
    """Names from files that were linked to an account when sorting held rows."""
    df = db.links_df()
    if df.empty:
        return
    st.divider()
    st.markdown("**Names from your files**")
    st.caption("When an imported file uses one of these names, its holdings go straight to the account. "
               "Remove one to sort that name again next time.")
    ed = st.data_editor(
        df.assign(remove=False)[["label", "account", "added", "remove"]], hide_index=True, width="stretch",
        key=f"links_{st.session_state.get('links_ver', 0)}", disabled=["label", "account", "added"],
        column_config={"label": "Name in the file", "account": "Goes to", "added": "Added",
                       "remove": st.column_config.CheckboxColumn("Remove", width="small")})
    gone = list(ed.loc[ed["remove"], "label"])
    if st.button(f"Remove {count(len(gone), 'link')}" if gone else "Remove links", disabled=not gone, key="links_remove"):
        db.delete_links(gone)
        st.session_state["links_ver"] = st.session_state.get("links_ver", 0) + 1
        st.rerun()


def _settings_groups() -> None:
    groups = db.groups_df()
    sg = db.symbol_groups_df()
    sg = sg.sort_values("group", key=lambda g: g.notna(), kind="stable", ignore_index=True)  # the ones to fill in come first
    st.subheader("Groups")
    _need = sorted(sg.loc[sg["group"].isna(), "symbol"])
    if _need:
        st.warning(f"**{count(len(_need), 'ticker')} {'has' if len(_need) == 1 else 'have'} no group yet:** " + ", ".join(_need[:12])
                   + (f" and {len(_need) - 12} more" if len(_need) > 12 else "") + ". Use Suggest groups below to fill them in.")
    if not _need:
        _hl_clear("groups")
    with _hl("groups"), st.expander(f"Suggest groups automatically{f' ({len(_need)} need a group)' if _need else ''}",
                     icon=":material/auto_awesome:" if _need else None,
                     expanded=bool(_need) or bool(st.session_state.get("group_suggestions"))):
        help_note("Checks a built-in list of common ETFs and funds first, then Yahoo Finance's fund category "
                  "(or the company's country for individual stocks). Nothing changes until you apply.", "Nothing changes until you apply.")
        recheck = st.checkbox("Also re-check tickers that already have a group")
        use_net = st.checkbox("Look up tickers that aren't in the built-in list on Yahoo Finance", value=use_internet,
                              disabled=not use_internet, help=NET_OFF if not use_internet else None)
        to_check = sorted(sg["symbol"]) if recheck else sorted(sg.loc[sg["group"].isna(), "symbol"])
        st.caption(f"{count(len(to_check), 'ticker')} to check." if to_check else "Every ticker already has a group.")
        if st.button("Suggest groups", disabled=not to_check, type="primary" if _need else "secondary"):
            with st.spinner("Looking up tickers..."):
                st.session_state["group_suggestions"] = suggest_groups(
                    to_check, use_internet=use_net, likely=likely_coins(db.holdings_df()),
                    prices=db.holdings_df().groupby("symbol")["price"].median().to_dict())
                st.session_state.pop("sugg_select", None)
        sugg = st.session_state.get("group_suggestions")
        if sugg:
            s_df = pd.DataFrame(sugg)
            s_df.insert(1, "Current group", s_df["Ticker"].map(dict(zip(sg["symbol"], sg["group"]))))
            s_df.insert(0, "Apply", s_df["Suggested group"].notna() & (s_df["Suggested group"] != s_df["Current group"]))
            options = list(dict.fromkeys([*groups["name"], *s_df["Suggested group"].dropna()]))
            sel_all = st.session_state.get("sugg_select")  # None = default ticks, True = all, False = none
            if sel_all is not None:
                s_df["Apply"] = s_df["Suggested group"].notna() & sel_all

            def _select(v: bool) -> None:
                st.session_state["sugg_select"] = v
                st.session_state["sugg_ver"] = st.session_state.get("sugg_ver", 0) + 1  # resets the table's ticks

            with st.container(horizontal=True, gap="small"):  # buttons sized to their text
                st.button("Select all", on_click=_select, args=(True,), width="content",
                          help="Ticks every row that has a suggested group.")
                st.button("Select none", on_click=_select, args=(False,), width="content")
            s_edit = st.data_editor(
                s_df, hide_index=True, key=f"sugg_edit_{st.session_state.get('sugg_ver', 0)}", width="stretch",
                disabled=["Ticker", "Current group", "Name", "Source"],
                column_config={"Apply": st.column_config.CheckboxColumn(width="small"),
                               "Suggested group": st.column_config.SelectboxColumn(options=options)},
            )
            chosen = s_edit[s_edit["Apply"] & s_edit["Suggested group"].notna()]
            new_groups = sorted(set(chosen["Suggested group"]) - set(groups["name"]))
            if new_groups:
                st.caption(f"Applying will also create {'this group' if len(new_groups) == 1 else 'these groups'}: " + ", ".join(new_groups) + ".")
            _btns = st.container(horizontal=True, gap="small")
            if _btns.button("Apply checked", type="primary", disabled=chosen.empty, width="content"):
                if new_groups:
                    db.save_groups(pd.concat([groups, pd.DataFrame({"name": new_groups})], ignore_index=True))
                db.save_symbol_groups(chosen.rename(columns={"Ticker": "symbol", "Suggested group": "group"})[["symbol", "group"]])
                del st.session_state["group_suggestions"]
                st.success(f"Saved groups for {count(len(chosen), 'ticker')}.")
                st.rerun()
            if _btns.button("Discard suggestions", width="content"):
                del st.session_state["group_suggestions"]
                st.rerun()

    help_note("A group is an asset class such as US Stocks. The preferred ticker is what buys go into "
              "(leave blank to use the largest holding in that group). Uninvested cash is not a group; "
              "use Cash Equivalents only for cash-like funds such as SGOV.", "About groups")
    def _check_groups(e: pd.DataFrame) -> str | None:
        if _blank(e["name"]).any():
            return "give the new group a name."
        if e["name"].astype(str).str.strip().str.lower().duplicated().any():
            return "two groups have the same name."
        return None

    def _save_groups(e: pd.DataFrame) -> str:
        db.save_groups(e)
        _rename_in_targets({o: str(n).strip() for o, n in zip(e["old_name"], e["name"]) if isinstance(o, str)})
        return "Groups saved."

    autosave_editor(
        groups.assign(old_name=groups["name"]),  # hidden: tells a renamed group from a new one
        "groups_edit", _save_groups, _check_groups, row_id="old_name", num_rows="dynamic", hide_index=True,
        column_order=["name", "preferred_symbol"],
        confirm_deletes="Delete {n} group{s}? The targets for {it} are deleted too, and the tickers in {it} are left with no group.",
        column_config={"name": st.column_config.TextColumn("Group", required=True, help="Renaming a group keeps its tickers "
                                                           "and targets. The Sectors tab knows Bonds, Cash Equivalents, Crypto and "
                                                           "Commodities by these names, so it's best to leave those four as they are."),
                       "preferred_symbol": st.column_config.TextColumn("Preferred ticker for buys")},
    )

    st.subheader("Which group each ticker belongs to")

    def _save_sg(e: pd.DataFrame) -> str:
        gone = set(sg["symbol"]) - set(e["symbol"].astype(str).str.strip().str.upper())
        db.save_symbol_groups(e, removed=gone)
        return "Ticker groups saved."

    def _check_sg(e: pd.DataFrame) -> str | None:
        if _blank(e["symbol"]).any():
            return "give the new row a ticker."
        return _listed_twice(e["symbol"])

    autosave_editor(
        sg, "sg_edit", _save_sg, _check_sg, row_id="symbol",
        hide_index=True, num_rows="dynamic",
        column_config={"symbol": st.column_config.TextColumn("Ticker"),
                       "group": st.column_config.SelectboxColumn("Group", options=list(groups["name"]))},
    )
    st.caption("Changes save automatically. A ticker you still hold stays in the table if you remove its row, with no group. "
               "Tickers with no group come first.")


def _import_activity_file(up) -> None:
    """The file chosen in Import a file is an activity file: show what's new in it, then add that."""
    try:
        parsed, warns = activity.parse(up.getvalue())
    except Exception as e:  # noqa: BLE001
        st.error(f"Could not read that CSV: {e}")
        return
    new, unknown, more = activity.match(parsed)
    for w in warns + more:
        st.warning(w)
    if len(unknown):
        st.warning(f"{count(len(unknown), 'row')} for an account you don't have {'is' if len(unknown) == 1 else 'are'} left out. Add the account first, or import its holdings.")
    here = len(parsed) - len(new) - len(unknown)
    st.info(f"This is an activity file: **{len(new)} new** entr{'y' if len(new) == 1 else 'ies'}" + (f", {here} already here." if here else "."))
    ask = int(new["repeats"].notna().sum())
    if ask:
        st.warning(f"{ask} may repeat an entry you have, with the date moved by a few days. You'll be asked about {'it' if ask == 1 else 'them'} "
                   "on the Activity tab.")
    gains = len(new.attrs.get("gains", []))
    if gains:
        st.info(f"It also has the realized gain of {gains} sell{'s' if gains > 1 else ''} you have without one.")
    if new.empty and not gains:
        return
    names = dict(zip(accounts["id"], accounts["name"]))
    trades = ["shares", "gain"] if new["type"].isin(activity.TRADES).any() else []
    if len(new):
        st.dataframe(new.assign(account=new["account_id"].map(lambda i: names.get(int(i))), type=new["type"].map(activity.TYPES),
                                **{c: new[c].astype(float) for c in ("amount", "shares", "gain")})[["day", "account", "type", "symbol", "amount", *trades, "note"]],
                     hide_index=True, width="stretch", placeholder="",
                     column_config={"day": "Date", "account": "Account", "type": "Type", "symbol": "Ticker", "note": "Note",
                                    "amount": st.column_config.NumberColumn("Amount", format="dollar"),
                                    "shares": st.column_config.NumberColumn("Shares", format="%.12g"),
                                    "gain": st.column_config.NumberColumn("Realized gain", format="dollar")})
    if st.button(f"Add {len(new)} to Activity" if len(new) else "Add the realized gains", type="primary"):
        r = activity.import_data(up.getvalue(), up.name, f"upload: {up.name}", pd.Timestamp.now().timestamp())
        _hl_clear("import")
        st.session_state["import_msg"] = r["message"]
        st.session_state["upload_n"] = st.session_state.get("upload_n", 0) + 1  # clears the file box
        st.session_state["settings_changed"] = True
        st.rerun()


def _import_gains_report(up) -> None:
    """The file chosen in Import a file is an Excel file: Robinhood's gain/loss report. Show what it fills in, then do that."""
    try:
        sells = gains.parse(up.getvalue())
    except ValueError as e:
        st.error(f"Could not read that file: {e}")
        return
    if accounts.empty:
        st.info("This is a realized gain/loss report. Import the sells it's for first: it only fills in their gains.")
        return
    names = dict(zip(accounts["id"], accounts["name"]))
    guess = gains.account_for(up.name, f"upload: {up.name}", sells)
    acct = st.selectbox("Which account is this report for?", list(names), index=list(names).index(guess) if guess in names else None,
                        format_func=names.get, placeholder="Choose an account", key=f"gains_for_{st.session_state.get('upload_n', 0)}_{up.name}")
    if acct is None:
        return
    m = gains.match(sells, acct)
    n = len(m["gains"])
    st.info(f"This is a realized gain/loss report. It has the gain of **{n}** sell{'' if n == 1 else 's'} you have without one"
            + (f"; {m['had']} already {'has' if m['had'] == 1 else 'have'} one." if m["had"] else "."))
    if m["left"]:
        st.warning(gains.left_text(m["left"]))
    if m["changed"]:
        st.info(f"{gains.changed_text(m['changed'])} You choose which to keep on the Activity tab, after the next step.")
    if (n or m["changed"]) and st.button("Add the realized gains" if n else "Continue", type="primary"):
        r = gains.import_data(up.getvalue(), up.name, f"upload: {up.name}", pd.Timestamp.now().timestamp(), account_id=int(acct))
        _hl_clear("import")
        st.session_state["import_msg"] = r["message"]
        st.session_state["upload_n"] = st.session_state.get("upload_n", 0) + 1  # clears the file box
        st.session_state["settings_changed"] = True
        st.rerun()


def _settings_import_file() -> None:
    settings_heading(
        "Import a file",
        "**Holdings:** symbol and shares are required; price, avg_cost, account, last_4 and group are optional.\n\n"
        "Broker exports (Robinhood, Fidelity, Schwab, Vanguard, E*TRADE and others) usually import as-is: "
        "title lines, totals and disclaimer rows are skipped, and an account column like 'Roth IRA ••••5678' "
        "is split into name and last 4.\n\n"
        "Use the account column for the account name (e.g. Roth IRA) and last_4 for the last 4 digits "
        "of the account number (e.g. 1234). Either one is enough; last_4 wins if both are given. "
        "Rows with symbol CASH become the account's cash.\n\n"
        "**Activity** (deposits, withdrawals, transfers, dividends, interest, buys, sells and fees): date, type, amount, and account or last_4 "
        "are required; symbol, shares, price, realized_gain, note and id are optional. For a trade, or coins moved from "
        "or to a wallet, shares and price can stand in for the amount. Only entries you don't have yet are added.\n\n"
        "**Robinhood's realized gain/loss report** (.xlsx): fills in the gain of sells on the Activity tab that have none.")
    names = dict(zip(accounts["name"], accounts["id"]))
    if not names:
        st.info("You have no accounts yet. Importing a file creates the accounts it names (you check them first). "
                "Rows with no account name wait in [Settings > Accounts](?go=settings-accounts) for you to sort.")
    with st.container(horizontal=True):
        st.download_button("Holdings template", TEMPLATE, file_name="holdings_template.csv", mime="text/csv")
        st.download_button("Activity template", activity.TEMPLATE, file_name="activity_template.csv", mime="text/csv")
    if "import_msg" in st.session_state and not st.session_state.get("settings_changed"):  # else the page is drawn again first, and would lose it
        st.success(st.session_state.pop("import_msg"))
    up = _hl("import").file_uploader("CSV file, or a gain/loss report", type=["csv", "xlsx"], key=f"csv_upload_{st.session_state.get('upload_n', 0)}")
    if up is not None and up.name.lower().endswith(".xlsx"):
        _import_gains_report(up)
        up = None
    if up is not None and activity.is_activity(up.getvalue()):
        _import_activity_file(up)
        up = None
    if up is not None:
        try:
            parsed, warns = parse_holdings_csv(up.getvalue())
        except Exception as e:  # noqa: BLE001
            st.error(f"Could not read that CSV: {e}")
            parsed, warns = None, []
        for w in warns:
            st.warning(w)
        if parsed is not None:
            how = st.radio("Import mode", ["Replace the account's holdings", "Add / update only these symbols"], horizontal=True)
            no_acct = _blank(parsed["account"]) & _blank(parsed["last_4"])
            # A new install has no accounts yet: offer to create the ones the file names.
            to_make = autoimport.new_accounts(zip(parsed["account"], parsed["last_4"])) if accounts.empty else None
            made_ed = None
            if to_make is not None and len(to_make):
                st.info(f"**{count(len(to_make), 'account')} will be created from the file.** Check the name "
                        "and type (Taxable, Traditional IRA or Roth); you can change them later in Settings > Accounts."
                        + (" Accounts with no last 4 are matched by name, so if you rename one, later imports "
                           "that use the file's name won't find it." if to_make["number"].isna().any() else ""))
                made_ed = st.data_editor(
                    to_make[["name", "number", "tax_type"]], hide_index=True, width="stretch",
                    key=f"imp_newacct_{st.session_state.get('upload_n', 0)}", disabled=["number"],
                    column_config={"name": st.column_config.TextColumn("Account name", required=True),
                                   "number": st.column_config.TextColumn("Last 4"),
                                   "tax_type": st.column_config.SelectboxColumn("Type", options=list(db.TAX_TYPES), format_func=str.title, required=True,
                                                    help="Taxable, Traditional IRA or Roth. Guessed from the name; trades are labeled by it.")})
                parsed["account_id"], acct_warns = pd.Series([None] * len(parsed), index=parsed.index, dtype=object), []
            else:
                parsed["account_id"], acct_warns = resolve_accounts(parsed, db.accounts_df(), None, links=db.links())
            for w in acct_warns:
                st.warning(w)
            ready = True
            skip = pd.Series(False, index=parsed.index)
            if no_acct.any():
                SKIP, LATER = "Skip these rows", "Decide later (keep them with no account)"
                _syms = list(dict.fromkeys(parsed.loc[no_acct, "symbol"].astype(str)))
                st.info(f"**{count(int(no_acct.sum()), 'row')} {'has' if no_acct.sum() == 1 else 'have'} no account:** " + ", ".join(_syms[:15])
                        + (" ..." if len(_syms) > 15 else "") + ". Which account should they go to?")
                pick = st.selectbox("Account for rows with no account", [*names, LATER, SKIP],
                                    index=None if names else 0,
                                    placeholder="Choose an account", label_visibility="collapsed",
                                    key=f"imp_noacct_{st.session_state.get('upload_n', 0)}",
                                    help="Decide later keeps them in Settings > Accounts, where you can move them "
                                         "to an account any time. They aren't counted until then.")
                if pick is None:
                    ready = False
                elif pick == SKIP:
                    skip = no_acct
                elif pick != LATER:
                    parsed.loc[no_acct, "account_id"] = int(names[pick])
            if (~no_acct).any():
                st.caption("Other rows go to the account in each row (last_4 first, then account name).")
            st.dataframe(parsed, hide_index=True, width="stretch")
            if not ready:
                st.caption("Choose an account above (or Skip these rows) to import.")
            if st.button("Import", type="primary", disabled=not ready):
                with db.transaction():  # the new accounts and their holdings, or neither
                    made_map = (autoimport.create_accounts_by_key(made_ed.assign(key=to_make["key"].values))
                                if made_ed is not None else {})
                    made = list(made_map.values())
                    if made:  # rows go to the account made for their key (works even if a name was edited)
                        parsed["account_id"] = autoimport.assign_new_accounts(parsed, made_map)
                    keep = parsed[~skip]
                    total = autoimport.apply_import(keep, replace=how.startswith("Replace"), replace_pending=False)
                held = int(keep["account_id"].isna().sum())
                _hl_clear("import")
                st.session_state["import_msg"] = ((f"Created {count(len(made), 'account')}: {', '.join(made)}. " if made else "")
                                                  + f"Imported {count(total, 'holding')} from {up.name}."
                                                  + (f" {count(held, 'row')} with no account {'is' if held == 1 else 'are'} waiting in Settings > Accounts."
                                                     if held else ""))
                st.session_state["upload_n"] = st.session_state.get("upload_n", 0) + 1  # clears the file box
                st.rerun()


def _settings_import() -> None:
    _settings_import_file()
    st.divider()
    _settings_autoimport()
    st.divider()
    _settings_rebuild()


def _entry_text(r: dict, keys=("day", "amount", "shares", "gain")) -> str:
    """These columns of an entry in one line, for a table."""
    def show(k: str, v) -> str:
        if k == "day":
            return f"{pd.Timestamp(v):%b} {pd.Timestamp(v).day}, {pd.Timestamp(v).year}"
        if k in ("amount", "gain"):
            return ("−" if v < 0 else "") + money(abs(v)) + (" gain" if k == "gain" else "")
        return f"{v:.12g} shares" if k == "shares" else str(v)
    return " · ".join(show(k, r[k]) if r[k] is not None else f"no {'realized gain' if k == 'gain' else k}" for k in keys)


def _settings_rebuild() -> None:
    """Make Activity match a file, after showing what would change (see core/rebuild.py)."""
    settings_heading("Rebuild activity from a file", "For when an earlier import had mistakes, such as wrong dates. It compares Activity with the file, shows what would change, and does "
               "nothing until you confirm.\n\nYour data is backed up first. Holdings, targets, settings and the saved days of Value over time stay as they are.")
    if "rebuild_msg" in st.session_state and not st.session_state.get("settings_changed"):  # else the page is drawn again first, and would lose it
        st.success(st.session_state.pop("rebuild_msg"))
    cfg, n = autoimport.settings(), st.session_state.get("rebuild_n", 0)
    newest = next(iter(autoimport.matching_files(cfg["folders"], cfg["activity_pattern"])), None)
    if newest and st.button(f"Compare with {newest.name}", key="rebuild_newest", help="The newest activity file in the folder above."):
        st.session_state["rebuild_file"] = str(newest)
    up = st.file_uploader("Or choose an activity file", type=["csv"], key=f"rebuild_upload_{n}")
    try:
        if up is not None:
            data, name, key, mtime = up.getvalue(), up.name, f"upload: {up.name}", pd.Timestamp.now().timestamp()
        elif st.session_state.get("rebuild_file"):
            path = Path(st.session_state["rebuild_file"])
            mtime, data, name, key = path.stat().st_mtime, path.read_bytes(), path.name, autoimport.file_key(path)
        else:
            return
        parsed, warns = activity.parse(data)
    except Exception as e:  # noqa: BLE001
        st.error(f"Could not read that file: {e}")
        return
    p = rebuild.plan(parsed)
    for w in warns + p.warnings:
        st.warning(w)
    if len(p.unknown):
        st.warning(f"{count(len(p.unknown), 'row')} for an account you don't have {'is' if len(p.unknown) == 1 else 'are'} left out.")
    names = dict(zip(accounts["id"].astype(int), accounts["name"]))
    same = p.same + len(p.gains)
    st.markdown(f"**{md_text(name)}:** {same} entr{'y' if same == 1 else 'ies'} already match{'es' if same == 1 else ''}.")

    def table(rows: list[dict], what: str, picks: dict, config: dict) -> pd.DataFrame:
        """A table of entries where only the columns in `picks` can be changed."""
        df = pd.DataFrame([{**picks_row, "Account": names.get(r["account_id"], ""), "Type": activity.TYPES[r["type"]], "Ticker": r["symbol"] or "", **rest}
                           for r, picks_row, rest in rows])
        at = hash(tuple((r["account_id"], r["type"], r["day"], r["amount"], r.get("id")) for r, _, _ in rows))  # ticks go by place: other rows, new table
        return st.data_editor(df, key=f"rebuild_{what}_{n}_{at}", hide_index=True, width="stretch", disabled=[c for c in df.columns if c not in picks],
                              column_config=config)

    choices, remove, restore = [], set(), set()
    if p.new:
        with st.expander(f"{len(p.new)} to add: only the file has {'it' if len(p.new) == 1 else 'them'}", key="rebuild_new"):
            st.dataframe(pd.DataFrame([{"Account": names.get(r["account_id"], ""), "Type": activity.TYPES[r["type"]], "Ticker": r["symbol"] or "",
                                        "Entry": _entry_text(r, [k for k in ("day", "amount", "shares", "gain") if r[k] is not None]), "Note": r["note"] or ""}
                                       for r in p.new]), hide_index=True, width="stretch")
    if p.gains:
        st.markdown(f"**{len(p.gains)}** sell{'s get' if len(p.gains) > 1 else ' gets'} the realized gain the file has.")
    if p.changed:
        st.markdown(f"**{len(p.changed)} different in the file.** Choose which to keep. What the file leaves blank stays as you have it.")
        rows = []
        for x in p.changed:
            keys = [k for k in ("day", "amount", "symbol", "shares", "gain", "note") if k in x["changes"] or k in ("day", "amount")]
            rows.append((x["mine"], {"Keep": x["choice"]}, {"Yours": _entry_text(x["mine"], keys), "File": _entry_text({**x["mine"], **x["changes"]}, keys),
                                                            "From": "Added by you" if rebuild.typed(x["mine"]) else "Imported"}))
        ed = table(rows, "changed", {"Keep": 1}, {"Keep": st.column_config.SelectboxColumn(
            "Keep", options=[rebuild.MINE, rebuild.FILE, rebuild.BOTH], required=True,
            help="Imported entries start on the file's version. Ones you added or edited, and ones you already answered, start on yours.")})
        choices = ed["Keep"].tolist()
    if p.missing:
        st.markdown(f"**{len(p.missing)} not in the file.** They stay unless you tick them.")
        ed = table([(x, {"Remove": False}, {"Entry": _entry_text(x, [k for k in ("day", "amount", "shares") if x[k] is not None]),
                                            "Similar in the file": _entry_text(x["similar"], ("day", "amount")) if x["similar"] else "",
                                            "From": "Added by you" if rebuild.typed(x) else "Imported", "Note": x["note"] or ""}) for x in p.missing],
                   "missing", {"Remove": 1}, {"Similar in the file": st.column_config.TextColumn(
                       "Similar in the file", width=190, help="An entry that would be added, for the same account and type and a close date. If it's the same money, tick Remove.")})
        remove = {p.missing[i]["id"] for i, tick in enumerate(ed["Remove"]) if tick}
    if p.hidden:
        st.markdown(f"**{len(p.hidden)} you deleted or left out** {'is' if len(p.hidden) == 1 else 'are'} in the file. They stay out unless you tick them.")
        ed = table([(x["row"], {"Bring back": False}, {"Entry": _entry_text(x["row"], [k for k in ("day", "amount", "shares") if x["row"][k] is not None]),
                                                       "Note": x["row"]["note"] or ""}) for x in p.hidden], "hidden", {"Bring back": 1}, {})
        restore = {i for i, tick in enumerate(ed["Bring back"]) if tick}
    if not (p.new or p.gains or p.changed or remove or restore):
        st.info("Nothing to change." if p.missing or p.hidden else "Activity already matches this file.")
        return
    adds, uses = len(p.new) + len(restore) + choices.count(rebuild.BOTH), choices.count(rebuild.FILE)
    st.caption(f"This adds {adds}, changes {uses + len(p.gains)} and removes {len(remove)}. *Undo the last import*, above, takes it back.")
    if st.button("Back up and rebuild", type="primary", key="rebuild_go"):
        try:
            backup = snapshots.before_rebuild()
        except (OSError, sqlite3.Error) as e:
            st.error(f"Nothing was changed, as the backup couldn't be saved: {e}")
            return
        st.session_state["rebuild_msg"] = rebuild.apply(p, name, key, mtime, choices, remove, restore) + f" Backup: {backup}"
        st.session_state.pop("rebuild_file", None)
        st.session_state["rebuild_n"] = n + 1  # clears the file box
        st.session_state["settings_changed"] = True
        st.rerun()


def _ask_report_account(cfg: dict) -> None:
    """Under Automatic import > Activity: which account a gain/loss report is for, when its name doesn't say."""
    if "gains_msg" in st.session_state and not st.session_state.get("settings_changed"):  # as with import_msg
        r = st.session_state.pop("gains_msg")
        (st.success if r["ok"] else st.warning)(r["message"])
        for w in r["warnings"]:
            st.warning(w)
    names = dict(zip(accounts["id"], accounts["name"]))
    if not names or not cfg["activity_enabled"]:
        return

    def _chosen(f, key: str) -> None:
        if st.session_state[key] is not None:
            st.session_state["gains_msg"] = autoimport.import_report_for(f, int(st.session_state[key]))
            st.session_state["settings_changed"] = True

    for f in autoimport.reports_without_account(cfg):
        key = f"gains_account_{f}"
        st.selectbox(f"Which account is {md_text(f.name)} for?", list(names), index=None, format_func=names.get, key=key,
                     placeholder="Choose an account", on_change=_chosen, args=(f, key),
                     help="The report doesn't say. Starting the file's name with the account's last 4 digits, such as 1234-2026.xlsx, answers it too.")


def _settings_autoimport() -> None:
    st.subheader("Automatic import")
    cfg = autoimport.settings()
    st.caption("Save your files in this folder. It's checked when the app opens and about once a minute.")
    st.text_input("Folder to watch", key=_cfg_widget_value("watch_folder", db.get_setting("watch_folder", "")),
                  placeholder=autoimport.imports_folder(), on_change=_save_cfg, args=("watch_folder",),
                  help="Leave blank for the imports folder inside the app's data folder. Files saved right in the data folder are read too.")
    if cfg["custom"] and not os.path.isdir(cfg["folder"]):
        st.warning(f"That folder doesn't exist: {cfg['folder']}")
    last_act = activity.last_import()
    for kind, label, on_key, name_key, about in (
            ("holdings", "Holdings", "auto_import", "watch_pattern",
             "When the newest matching CSV is newer than the last import, each account in the file has its holdings replaced. "
             "Other accounts are left alone."),
            ("activity", "Activity", "activity_import", "activity_pattern",
             "Every new or changed matching CSV adds the money moved, earnings, trades and fees you don't have yet. "
             "Nothing is replaced, so files can overlap. Robinhood's realized gain/loss reports (.xlsx) in the folder are read too, "
             "whatever their name: they fill in the gain of sells that have none.")):
        on, pattern = (cfg["enabled"], cfg["pattern"]) if kind == "holdings" else (cfg["activity_enabled"], cfg["activity_pattern"])
        with st.container(border=True, key=f"autoimp_{kind}"):
            c1, c2, c3 = st.columns([3, 3, 1.6], vertical_alignment="bottom")
            c1.toggle(label, key=_cfg_widget_value(on_key, on), on_change=_save_cfg, args=(on_key, "bool"), help=about)
            c2.text_input("File name contains", key=_cfg_widget_value(name_key, pattern), on_change=_save_cfg, args=(name_key,))
            now = c3.button("Import now", key=f"import_now_{kind}", help="Reads the newest matching file even if it hasn't changed.")
            newest = (autoimport.newest_holdings(cfg) if kind == "holdings"
                      else next(iter(autoimport.activity_files(cfg)), None))
            other = newest and on and autoimport.also_watched_by(newest, kind)
            if other:
                st.warning(f"The profile {md_text(other)} watches this folder for the same files, so nothing is imported automatically here. "
                           "Choose another folder, or a file name only this profile's files have.")
            last = autoimport.last_import()["summary"] if kind == "holdings" else (last_act or {}).get("summary")
            st.caption((f"Newest file: {newest.name}." if newest else f"No CSV with \"{pattern}\" in its name there yet.")
                       + (f" Last import: {last}" if last else ""))
            if now:
                r = autoimport.check(force=True) if kind == "holdings" else autoimport.check_activity(force=True)
                (st.success if r and r["ok"] else st.warning)(r["message"] if r else "Nothing to import.")
                for w in (r or {}).get("warnings", []):
                    st.warning(w)
            if kind == "activity":
                _ask_report_account(cfg)
                last_act = activity.last_import()  # it may have just changed
                if last_act and last_act["added"]:
                    st.button(f"Undo the last import ({last_act['added']} entr{'y' if last_act['added'] == 1 else 'ies'})", key="undo_activity",
                              help="Takes out what that import added. The file is read again only when it changes, or with Import now.",
                              on_click=lambda: (activity.undo_import(last_act["added_batch"]), st.session_state.update(settings_changed=True)))


def _settings_rebalancing() -> None:
    st.subheader("Rebalancing defaults")
    c1, c2 = st.columns(2)
    with c1:
        _hl("drift").number_input("Drift threshold (percentage points)", min_value=0.0, max_value=50.0, step=0.5,
                    key=_cfg_widget_value("drift_threshold", threshold), on_change=_save_cfg, args=("drift_threshold",),
                    help="A group is out of band when its share of the account is this many points away from target.")
    c2.number_input("Minimum trade ($)", min_value=0.0, step=5.0,
                    key=_cfg_widget_value("min_trade", min_trade), on_change=_save_cfg, args=("min_trade",))
    c1.selectbox("Default mode", MODES, key=_cfg_widget_value("default_mode", db.get_setting("default_mode", MODES[0])),
                 on_change=_save_cfg, args=("default_mode",))
    with c2:
        _hl("min_holding").number_input("Ignore holdings worth less than ($)", min_value=0.0, step=10.0,
                    key=_cfg_widget_value("min_holding", min_holding), on_change=_save_cfg, args=("min_holding",),
                    help="0 = off. Holdings below this value with no target (or a 0% target) are left out of "
                         "balances, drift and trades, so they're never sold. Checked per account. "
                         "Holdings that have a target always count.")
    st.caption("Default mode is used when the app opens. You can still switch Mode in the sidebar.")



def _settings_appearance() -> None:
    st.subheader("Appearance")
    cur = db.get_setting("theme", "") or "system"
    if "cfg_theme" not in st.session_state:
        st.session_state["cfg_theme"] = next(k for k, v in THEMES.items() if v == cur)

    def _save_theme() -> None:
        new = THEMES[st.session_state["cfg_theme"]]
        old = db.get_setting("theme", "") or "system"
        db.set_setting("theme", new)
        if new == "system" and old != "system":
            st.session_state["_reload_for_theme"] = True  # the page reloads once to pick up the system theme
        st.session_state["settings_changed"] = True

    st.toggle("Show help text", key=_cfg_widget_value("show_help", show_help()), on_change=_save_cfg, args=("show_help", "bool"),
              help="Off puts the long explanations behind a ? that shows them when you hover over it. Warnings, results and questions always show.")
    st.radio("Theme", list(THEMES), key="cfg_theme", horizontal=True, on_change=_save_theme,
             help="Use system default follows your computer's light or dark setting.")
    st.radio("Theme color", list(THEME_COLORS), horizontal=True,
             key=_cfg_widget_value("theme_color", db.get_setting("theme_color", "Default")),
             on_change=_save_cfg, args=("theme_color",),
             help="Accent color for buttons, the selected tab, checkboxes and other highlights.")
    _dark = getattr(getattr(st.context, "theme", None), "type", None) == "dark"
    # a color dot in front of each choice
    st.markdown("<style>" + "".join(
        f'.st-key-cfg_theme_color [role=radiogroup] > :nth-child({n}) [data-testid=stMarkdownContainer] p::before'
        f'{{content:"";display:inline-block;width:.75rem;height:.75rem;border-radius:50%;margin-right:.35rem;'
        f'vertical-align:-.05rem;background:{(v or ("#c53948", "#cf4250"))[1 if _dark else 0]}}}'
        for n, (k, v) in enumerate(THEME_COLORS.items(), 1)) + "</style>", unsafe_allow_html=True)
    st.select_slider("Text size", options=list(FONT_SIZES),
                     key=_cfg_widget_value("font_size", db.get_setting("font_size", "Default")),
                     on_change=_save_cfg, args=("font_size",),
                     help="Makes all text and controls in the app larger or smaller.")
    st.caption("Saved in your data folder, so it carries over to updates.")


def _settings_market() -> None:
    st.subheader("Market data")
    _hl("internet").toggle("Use internet lookups (Yahoo Finance)", key=_cfg_widget_value("use_internet", use_internet),
              on_change=_save_cfg, args=("use_internet", "bool"),
              help="Turn off to stop every Yahoo call: Refresh prices, sector data and Suggest groups' lookups.")
    st.checkbox("Refresh prices when the app starts, and on each new day", key=_cfg_widget_value("auto_refresh_prices", _flag("auto_refresh_prices")),
                on_change=_save_cfg, args=("auto_refresh_prices", "bool"),
                help="If you leave the app open overnight, prices are refreshed after midnight, and again the first time you use it that day.")
    st.checkbox("Also every hour while the app is open", key=_cfg_widget_value("refresh_hourly", _flag("refresh_hourly", "1")),
                on_change=_save_cfg, args=("refresh_hourly", "bool"), disabled=not _flag("auto_refresh_prices"),
                help="Keeps each day's value on the graph close to the day's end. It waits until you haven't clicked anything for 5 minutes.")
    st.number_input("Refresh sector data automatically when it's older than (days, 0 = never)",
                    min_value=0, max_value=365, step=1,
                    key=_cfg_widget_value("sector_auto_days", int(db.get_setting("sector_auto_days", "30"))),
                    on_change=_save_cfg, args=("sector_auto_days",),
                    help="Checked when you open the Sectors tab.")
    sc1, sc2 = st.columns([1, 3])
    with sc1:
        _sector_clicked = _hl("sector").button(
            "Refresh sector data", disabled=not use_internet, width="stretch", on_click=_hl_clear, args=("sector",),
                  help=NET_OFF if not use_internet else
                  "Gets sector data from Yahoo Finance for every stock and fund you hold, including ones "
                  "showing as Unknown.")
    if _sector_clicked:
        _syms = sectors.looked_up(db.holdings_df())
        with st.spinner(f"Getting sector data for {count(len(_syms), 'ticker')}..."):
            res = sectors.refresh(_syms)
        if res["error"]:
            st.error(res["error"])
        elif res["missing"]:
            _known = {s for s, w in sectors.load_weights().items() if w}
            _kept, _none = [s for s in res["missing"] if s in _known], [s for s in res["missing"] if s not in _known]
            st.warning(f"Updated {count(res['updated'], 'ticker')}."
                       + (f" No sector data on Yahoo for: {', '.join(_none)}. They show as Unknown." if _none else "")
                       + (f" Yahoo didn't send sectors for: {', '.join(_kept)}. They keep the data saved before." if _kept else ""))
        else:
            st.success(f"Updated sector data for {count(res['updated'], 'ticker')}.")
    _sts = sectors.last_updated(sectors.looked_up(db.holdings_df()))
    if _sts:
        _t = pd.Timestamp(_sts)
        sc2.caption(f"Sector data as of {_t:%b} {_t.day}, {_t.hour % 12 or 12}:{_t:%M} {_t:%p}.")



def _settings_profiles() -> None:
    settings_heading("Profiles", "Keep another set of accounts apart from yours, such as a parent's. Each profile has its own accounts, holdings, "
               "targets, history, settings and backups, and nothing is combined. Only the look (Appearance) is shared.")
    if "profile_msg" in st.session_state:
        _ok, _msg = st.session_state["profile_msg"]
        if not st.session_state.get("settings_changed"):  # else the page is about to be drawn again: show it there too
            del st.session_state["profile_msg"]
        (st.success if _ok else st.warning)(_msg)

    def _done(message: str, ok: bool = True) -> None:
        st.session_state["profile_msg"] = (ok, message)
        st.session_state["settings_changed"] = True

    def _rename(pid: str) -> None:
        new = st.session_state[f"profile_name_{pid}"].strip()
        if new == all_profiles.get(pid):
            return
        problem = profiles.name_problem(new, pid)
        if problem:
            del st.session_state[f"profile_name_{pid}"]  # back to the saved name
            return _done(problem, ok=False)
        try:
            profiles.rename(pid, new)
        except OSError as e:
            return _done(f"Couldn't save the name: {e.strerror or e}.", ok=False)
        _done(f"Renamed to {md_text(new)}.")

    def _remove(pid: str) -> None:
        st.session_state.pop("profile_removing", None)
        try:
            to = profiles.remove(pid)
        except (OSError, ValueError) as e:
            return _done(f"Couldn't remove it: {getattr(e, 'strerror', None) or e}. Close any tab that shows it and try again.", ok=False)
        _done(f"Removed {md_text(all_profiles[pid])}. Its data was moved to {md_text(to)}. Delete that folder if you don't want to keep it.")

    with st.container(key="profile_rows"):
        for pid, name in profiles.every().items():
            c1, c2, c3 = st.columns([4, 1.6, 1.4], vertical_alignment="center")
            c1.text_input(f"Name of {name}", value=name, key=f"profile_name_{pid}", max_chars=profiles.MAX_NAME,
                          label_visibility="collapsed", on_change=_rename, args=(pid,))
            if pid == profile_id:
                c2.caption("Open now")
            else:
                c2.html(profile_link(pid, "Open"))
            if pid not in (profile_id, profiles.MAIN):
                c3.button("Remove", key=f"profile_remove_{pid}", on_click=lambda p=pid: st.session_state.update(profile_removing=p))
            if st.session_state.get("profile_removing") == pid:
                st.warning(f"Remove **{md_text(name)}** from the app? Its data is moved to a folder named profiles-removed, not deleted.")
                b1, b2, _ = st.columns([1.3, 1, 4])
                b1.button("Yes, remove", key=f"profile_yes_{pid}", type="primary", on_click=_remove, args=(pid,))
                b2.button("Cancel", key=f"profile_no_{pid}", on_click=lambda: st.session_state.pop("profile_removing", None))

    _n = len(all_profiles)  # a new number after adding one empties the form
    with st.form("profile_add", border=True):
        st.markdown("**Add a profile**")
        new = st.text_input("Name", key=f"profile_new_{_n}", max_chars=profiles.MAX_NAME, placeholder="Mom")
        copy = st.checkbox(f"Copy the groups, combined targets and rebalancing settings from {md_text(profile_name)}", key=f"profile_copy_{_n}",
                           help="Accounts, holdings, history and each account's own targets are never copied.")
        if st.form_submit_button("Add profile", type="primary"):
            try:
                profiles.create(new, copy_from=profile_id if copy else None)
            except ValueError as e:
                st.warning(str(e))
            except OSError as e:
                st.warning(f"Couldn't make the profile: {e.strerror or e}.")
            else:
                _done(f"Added {md_text(new.strip())}. Click Open to start on it, or switch any time in the menu at the top of the sidebar.")
                st.rerun(scope="app")
    st.caption("Profiles have no password: anyone who can open the app can see all of them. The wash-sale warning only compares "
               "accounts in the same profile, so it won't catch one with a spouse's account kept in another profile.")


def _settings_auto_backup() -> None:
    st.subheader("Automatic backups")
    cfg = snapshots.settings()

    def _save(key: str, kind: str = "str") -> None:
        _save_cfg(key, kind)
        st.session_state.pop("_backup_checked", None)  # a backup may be due with the new settings

    with _hl("auto_backup"):
        st.toggle("Back up my data automatically", key=_cfg_widget_value("auto_backup", cfg["enabled"]),
                  on_change=_save, args=("auto_backup", "bool"),
                  help="Saves a copy when the app opens, before that day's import or price refresh, if one is due.")
        c1, c2, c3 = st.columns([2, 2, 5])
        _every = db.get_setting("backup_every", "Every day")
        c1.selectbox("How often", list(snapshots.EVERY), disabled=not cfg["enabled"],
                     key=_cfg_widget_value("backup_every", _every if _every in snapshots.EVERY else "Every day"),
                     on_change=_save, args=("backup_every",))
        c2.number_input("Backups to keep", min_value=1, max_value=365, step=1, disabled=not cfg["enabled"],
                        key=_cfg_widget_value("backup_keep", cfg["keep"]), on_change=_save, args=("backup_keep",),
                        help="When a new backup is saved, the oldest automatic ones beyond this number are deleted. "
                             "Other files in the folder are never touched.")
        c3.text_input("Folder", key=_cfg_widget_value("backup_folder", db.get_setting("backup_folder", "")),
                      placeholder=snapshots.default_folder(), disabled=not cfg["enabled"], on_change=_save, args=("backup_folder",),
                      help="Leave blank for the app's backups folder. A folder on another drive also protects you if this one fails.")
    if cfg["enabled"] and not os.path.isdir(cfg["folder"]) and not os.path.isdir(os.path.dirname(os.path.abspath(cfg["folder"]))):
        st.warning(f"That folder doesn't exist, so backups aren't being saved: {cfg['folder']}")
    have = snapshots.saved(cfg["folder"])
    last = f"{have[0][0]:%b} {have[0][0].day}, {have[0][0].year}" if have else ""
    st.caption(f"Saved in **{cfg['folder']}**. "
               + (f"{len(have)} there now, the latest from {last}." if have else "None there yet."))
    if st.button("Back up now", help="Saves today's automatic backup again with your data as it is now."):
        b = snapshots.run(force=True)
        st.session_state["backup_msg"] = (b["ok"], b["message"])
        st.rerun(scope="fragment")
    if "backup_msg" in st.session_state:
        _ok, _msg = st.session_state.pop("backup_msg")
        (st.success if _ok else st.warning)(_msg)


def _settings_data() -> None:
    _settings_auto_backup()
    st.divider()
    st.subheader("Backup & restore")
    st.caption(f"Your data is saved in **{os.path.abspath(db.db_path())}**. App updates never touch it.")
    st.download_button("Download a backup", db.backup_bytes(),
                       file_name=f"portfolio-backup{_file_tag}-{pd.Timestamp.now():%Y-%m-%d}.db",
                       mime="application/octet-stream")
    up = _hl("restore").file_uploader("Restore from a backup", type=["db"], key="restore_file",
                                       help="Choose a downloaded backup, or one from the automatic backups folder above.")
    if up is not None:
        st.warning((f"This replaces everything in the profile **{md_text(profile_name)}**. " if many_profiles else "")
                   + "Restoring replaces all your accounts, holdings, targets and settings with the backup's. "
                   "Your current data is saved in the data folder first, as portfolio-before-restore with the date and time.")
        if st.button("Restore this backup", type="primary"):
            try:
                kept = db.restore_from_bytes(up.getvalue())
            except ValueError as e:
                st.error(str(e))
            else:
                for k in [k for k in st.session_state if k.startswith(("cfg_", "dep_", "tb_", "cash_to_add"))]:
                    del st.session_state[k]
                left = autoimport.leave_current_files()
                st.session_state["flash"] = ("success", f"Restored. Your previous data was saved as {kept}." + (
                    " The files in your import folder weren't imported again, as that would replace what was restored. To import them, use Import now in "
                    "[Settings > Import](?go=settings-import)." if left else ""))
                _close_settings()
                st.rerun()



def _day(text: str) -> str:
    """2026-12-29 as Dec 29, 2026; any other text as it is."""
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        return text
    t = pd.Timestamp(text)
    return f"{t:%b} {t.day}, {t.year}"


def _release() -> dict | None:
    """What GitHub last said about updates: to this tab, or at the start."""
    return st.session_state.get("release") or updates.found()


def _install_update(r: dict, bar) -> None:
    """Download and check the update, back up the data, and leave the rest to run.py. bar shows how far it is."""
    last = {"text": "", "time": 0.0}

    def told(text: str, share: float) -> None:
        now, kind = time.monotonic(), text.split(":")[0]
        if kind != last["text"] or share >= 1 or now - last["time"] > 0.15:  # a few times a second is enough
            last.update(text=kind, time=now)
            bar.progress(share, text)

    try:
        files = updates.download(str(APP_DIR.parent), app_version()[0], r["newest"], told)
        told("Backing up your data", 1)
        snapshots.before_update(r["newest"])
        updates.hand_over(files, told)
    except updates.UpdateError as e:
        st.session_state["update_error"] = str(e)
        st.rerun(scope="fragment")
    except (OSError, sqlite3.Error) as e:
        st.session_state["update_error"] = f"Your data couldn't be backed up ({e}), so nothing was installed."
        st.rerun(scope="fragment")
    _close_settings()
    st.session_state["installing"] = (r["newest"], any(n.startswith("python/") for n in files))
    st.rerun(scope="app")


def _ask_install(r: dict, ver: str) -> None:
    """The question in a popup over Settings. Streamlit can't open a second dialog, so this is a box that CSS lifts out."""
    with st.container(key="update_ask"):
        box = st.empty()
        with box.container():
            st.markdown(f"#### Install version {r['newest']}?")
            st.markdown(f"The app downloads it from GitHub, backs up your data and starts again. Your data stays as it is. If the new version "
                        f"doesn't start, {ver} is put back.")
            with st.container(horizontal=True, horizontal_alignment="right"):
                st.button("Cancel", key="update_cancel", on_click=lambda: st.session_state.pop("update_confirm", None))
                go = st.button("Install", type="primary", key="update_go")
        if go:
            for k in ("update_confirm", "update_error"):
                st.session_state.pop(k, None)
            # The buttons go away: Streamlit runs a click in a dialog only after this has finished, so Cancel couldn't stop it.
            # Closing Settings does.
            with box.container():
                st.markdown(f"#### Getting version {r['newest']}")
                st.markdown("Keep this page open. If you press Esc, it stops and nothing is installed.")
                bar = st.progress(0.0, "Asking GitHub")
            _install_update(r, bar)


def _about_update() -> None:
    """The box with the version, "Check for updates" and "Install update"."""
    ver, built = app_version()
    with st.container(border=True, key="about_version"):
        c1, c2 = st.columns([3, 1.3], vertical_alignment="center")
        c1.markdown(f"**Portfolio Manager {ver}**  \n" + (f":small[:gray[Built {_day(built)} ·]] " if built else "")
                    + f":small[[View on GitHub](https://github.com/{updates.PROJECT})]")
        if c2.button("Check for updates", width="stretch", disabled=not use_internet,
                     help="Asks GitHub for the newest release. Nothing about your accounts is sent."):
            for k in ("release", "update_error", "update_confirm"):
                st.session_state.pop(k, None)
            try:
                with st.spinner("Checking..."):
                    st.session_state["release"] = updates.check(str(APP_DIR.parent), ver)
            except updates.UpdateError as e:
                st.session_state["update_error"] = str(e)
        st.checkbox("Check when the app starts", key=_cfg_widget_value("check_updates", _flag("check_updates")), disabled=not use_internet,
                    on_change=_save_cfg, args=("check_updates", "bool"),
                    help='Shows "Update available" beside the version in the sidebar. It never installs anything by itself.')
        if not use_internet:
            st.caption(NET_OFF)
        r, error = _release(), st.session_state.get("update_error")
        if error:
            st.warning(md_text(error))
        if not r:
            return
        st.divider()
        if not r["newer"]:
            st.caption("You have the newest version." if r["newest"] == ver else f"You have {ver}. The newest release is {r['newest']}.")
            return
        st.markdown(f"**Portfolio Manager {r['newest']} is available**" + (f" · released {_day(r['date'])}" if r["date"] else ""))
        if r["notes"].strip():
            with st.expander(f"What's new since {ver}" if r["versions"] > 1 else f"What's new in {r['newest']}"):
                st.markdown(r["notes"])
        with st.container(horizontal=True, vertical_alignment="center"):
            if not r["why_not"]:
                st.button("Install update", type="primary", disabled=not use_internet,
                          on_click=lambda: st.session_state.update(update_confirm=True))
            st.link_button("Open the download page", r["page"], type="tertiary", icon=":material/open_in_new:")
        if st.session_state.get("update_confirm"):
            _ask_install(r, ver)
        if r["why_not"]:
            st.caption(f"It can't be installed from here. {r['why_not']} The steps are under Updating in the readme below.")


def _settings_about() -> None:
    import platform
    st.subheader("About")
    st.caption("Suggests rebalancing trades for your accounts. It never connects to a broker and never "
               "places orders: you place any trades yourself.")
    _about_update()

    def file(label: str, name: str) -> None:
        with st.expander(label):
            p = _doc_path(name)
            if p is None:
                st.caption(f"{name} wasn't found next to the app folder.")
                return
            with st.container(height=420, border=False):
                _txt = p.read_text(encoding="utf-8", errors="replace")
                st.markdown(re.sub(r"\A\s*# [^\n]*\n", "", _txt))  # the tab already names the file

    _head, _changes = latest_changes()
    if _changes:
        with st.expander(f"What's new in {_head}"):
            st.markdown(_changes)
    file("Changelog", "CHANGELOG.md")
    data, app = os.path.abspath(db.db_path()), str(APP_DIR)
    _sec = sectors.last_updated(sectors.looked_up(db.holdings_df()))
    if _sec:
        _sec = _day(f"{pd.Timestamp(_sec):%Y-%m-%d}")
    market = [prices_as_of(), f"Sector data: {_sec or 'none yet'}",
              f"Source: Yahoo Finance (internet lookups {'on' if use_internet else 'off'})"]
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Your files**")
        st.caption(f"Data: {md_text(data)}  \nApp: {md_text(app)}")
        if hasattr(os, "startfile") and st.button("Open data folder", help="Opens the folder in File Explorer."):
            os.startfile(os.path.dirname(data))  # Windows only; the app runs locally
    with c2:
        st.markdown("**Market data**")
        st.caption("  \n".join(market))
    versions = [f"Python {platform.python_version()}", *(f"{n} {_pkg_version(p)}" for n, p in (
        ("Streamlit", "streamlit"), ("pandas", "pandas"), ("yfinance", "yfinance")))]
    with st.container(horizontal=True, vertical_alignment="center"):
        st.caption(" · ".join(versions), width="content")
        with st.popover("Copy details", type="tertiary"):
            st.caption("Use the copy button at the top right. The folders are included, but nothing about your accounts.")
            st.code("\n".join([f"Portfolio Manager {app_version()[0]}", f"Data: {data}", f"App: {app}", *market, *versions]), language=None)
    st.markdown("#### Help")
    if db.get_setting("setup_hidden", "0") == "1" and not all(x["done"] for x in setup_steps() if not x["optional"]):
        if st.button("Show the Getting started steps", icon=":material/checklist:"):
            db.set_setting("setup_hidden", "0")
            st.session_state["settings_changed"] = True
            st.rerun()
    file("Readme", "README.md")


@st.dialog("Settings", width=1000, on_dismiss=_close_settings)
def settings_dialog() -> None:
    _settings_nav_css()
    _hl_css()
    nav, main = st.columns([1, 4], gap="medium")
    with nav.container(key="settings_nav"):
        if many_profiles:
            st.caption(f"Profile: **{md_text(profile_name)}**")
        _badges = {"Groups": len(_ungrouped_tickers()) or None,
                   "Accounts": len(db.pending_df()) or ("" if accounts.empty else None)}
        section = st.radio("Section", SETTINGS_SECTIONS, key="settings_section", label_visibility="collapsed",
                           on_change=lambda: st.session_state.pop("settings_hl", None),
                           format_func=lambda x: x if _badges.get(x) is None else f"{x}  ⚠️ {_badges[x]}".rstrip())
    with main:
        {"Accounts": _settings_accounts, "Import": _settings_import, "Groups": _settings_groups, "Rebalancing": _settings_rebalancing, "Market data": _settings_market,
         "Profiles": _settings_profiles, "Appearance": _settings_appearance, "Backup": _settings_data, "About": _settings_about}[section]()

    st.divider()
    if st.button("Done", type="primary"):
        _close_settings()
        st.rerun()
    if st.session_state.pop("settings_changed", False):
        # A change inside the dialog only reruns the dialog. Rerun the whole page so values behind it
        # (cash needed, trades, drift) update right away; the dialog stays open because settings_open is set.
        st.rerun(scope="app")


# ---- automatic backup: before today's import or price refresh changes anything ----
def _backup_if_due() -> None:
    today = f"{pd.Timestamp.now():%Y-%m-%d}"
    if st.session_state.get("_backup_checked") == today:
        return
    st.session_state["_backup_checked"] = today
    b = snapshots.run()
    if b and not b["ok"]:
        st.session_state["flash"] = ("warning", b["message"] + " Check the folder in [⚙️ Settings > Backup](?go=settings-backup--auto).")


_backup_if_due()


# ---- auto-import (watched folder) ----
def _report_import(r: dict) -> None:
    st.session_state["flash"] = ("success" if r["ok"] else "warning", r["message"])
    st.session_state["flash_warnings"] = r.get("warnings", [])


# ---- the days the app wasn't opened: before an import, while the holdings are still those of the last saved day ----
if use_internet and st.session_state.get("_caught_up") != f"{pd.Timestamp.now():%Y-%m-%d}":
    st.session_state["_caught_up"] = f"{pd.Timestamp.now():%Y-%m-%d}"
    if catchup.missed_days() or catchup.waiting():
        with st.spinner("Getting past prices for the days the app wasn't open..."):
            catchup.fill()

_r = autoimport.check_all()
if _r:
    _report_import(_r)
    accounts = db.accounts_df()
    active = accounts[accounts["excluded"] == 0]
    excluded = accounts[accounts["excluded"] == 1]


st.session_state["_page_day"] = f"{pd.Timestamp.now():%Y-%m-%d}"
st.session_state["_page_drawn"] = time.time()


def _hourly_refresh_due() -> bool:
    """An hour since the last refresh, with nobody using the page (drawing it again could interrupt typing)."""
    ss, now = st.session_state, time.time()
    if not (db.get_setting("use_internet", "1") == "1" and _flag("auto_refresh_prices") and _flag("refresh_hourly", "1")):
        return False
    if ss.get("settings_open") or now - ss["_page_drawn"] < 300 or now - ss.get("_prices_tried", 0) < 3600:
        return False
    try:  # refreshed with the button, or in another tab
        last = pd.Timestamp(db.get_setting("prices_updated_at") or "2000-01-01").to_pydatetime().timestamp()
    except ValueError:
        last = 0
    return prices_source() != "Yahoo Finance" or now - last >= 3600


@st.fragment(run_every=60)
def _watch_folder() -> None:
    r = autoimport.check_all()
    if r:
        _report_import(r)
        st.rerun(scope="app")
    if st.session_state["_page_day"] != f"{pd.Timestamp.now():%Y-%m-%d}":  # past midnight: refresh prices and save the new day's value
        st.session_state["_new_day"] = True
        st.rerun(scope="app")
    if _hourly_refresh_due():
        st.session_state["_refresh_now"] = True
        st.rerun(scope="app")


def _update_note() -> None:
    """Drawn again by itself while the check at the start runs, so the rest of the page isn't."""
    if (_release() or {}).get("newer") and st.button("Update available", key="update_note", help="Shows what's new and lets you install it",
                                                     on_click=_open_settings_link, args=("settings-about",)):
        st.rerun(scope="app")


def price_notes(res: dict) -> list[str]:
    """What to say about quotes that didn't fit the saved price."""
    out = []
    if res["kept"]:
        out.append(f"Kept your price for {', '.join(res['kept'])}: Yahoo's is nowhere near it, so it may be for something else with "
                   "the same ticker. If yours is out of date, change it on the Holdings tab.")
    if res["coins"]:
        out.append(f"Priced as a crypto coin: {', '.join(res['coins'])}. Set the group to Crypto in [⚙️ Settings > Groups](?go=settings-groups).")
    return out


with st.sidebar:
    # On a new day too, or it would be saved with old prices: by itself after midnight, and again when the app is first used that day.
    _refresh_key = (f"{pd.Timestamp.now():%Y-%m-%d}", not st.session_state.pop("_new_day", False))
    _hourly = st.session_state.pop("_refresh_now", False)
    if use_internet and _flag("auto_refresh_prices") and (_hourly or st.session_state.get("auto_refreshed") != _refresh_key):
        st.session_state["auto_refreshed"] = _refresh_key if not _hourly else st.session_state.get("auto_refreshed")
        st.session_state["_prices_tried"] = time.time()
        with st.spinner("Refreshing prices..."):
            res = refresh_prices()
        if res["error"]:
            st.warning(res["error"])
        for _note in price_notes(res):
            st.warning(_note)

    st.markdown('<div class="sb-app-name">Portfolio Manager</div>', unsafe_allow_html=True)
    if many_profiles:
        with st.container(key="profile_menu"):
            with st.popover(md_text(profile_name), icon=":material/person:", width="stretch"):
                st.html("".join(profile_link(p, n) for p, n in all_profiles.items() if p != profile_id))
                st.markdown("[Manage profiles](?go=settings-profiles)")
    picked, picked_id = ALL, None  # the account every tab shows
    if len(accounts):
        if st.session_state.get("acct_pick") not in [ALL, *accounts["name"]]:
            st.session_state["acct_pick"] = ALL  # renamed or removed
        st.subheader("Account", help="Every tab shows this account, or all of them. On Overview, the lists of accounts and savings goals always "
                                     "show everything.")
        picked = st.selectbox("Account", [ALL, *accounts["name"]], key="acct_pick", label_visibility="collapsed")
        picked_id = next((int(i) for i, n in zip(accounts["id"], accounts["name"]) if n == picked), None)
        st.divider()
    picked_active = picked_id is None or picked_id in set(active["id"])  # whether it's rebalanced
    if "mode_label" not in st.session_state:
        _m = db.get_setting("default_mode", MODES[0])
        st.session_state["mode_label"] = _m if _m in MODES else MODES[0]
    st.subheader("Mode", help="Buy only puts the cash you add into underweight groups and never sells.")
    mode_label = st.radio("Mode", MODES, key="mode_label", label_visibility="collapsed")
    mode = "deposits" if mode_label.startswith("Buy") else "full"

    st.divider()
    st.subheader("Cash to add", help="Optional. Rebalancing and targets leave out uninvested cash. Enter how "
                 "much cash (already in the account or a new deposit) to put into this rebalance.")
    # Kept apart from the boxes: Streamlit forgets a box's amount while another account is picked and it isn't drawn
    _cash = st.session_state.setdefault("cash_to_add", {})
    if active.empty:
        st.caption("Your accounts show up here once you add them.")
    elif not picked_active:
        st.caption(f"{md_text(picked)} isn't rebalanced.")
    for a in active.itertuples():
        if picked_id not in (None, a.id):
            continue
        st.session_state.setdefault(f"dep_{a.id}", _cash.get(a.id, 0.0))
        with st.container(key=f"cashbox_{a.id}"):  # account name + clickable available cash on one line, box below
            has_amount = bool(st.session_state.get(f"dep_{a.id}"))
            n_col, c_col = st.columns([1, 2] if has_amount else [1, 1], vertical_alignment="center", gap="small")
            n_col.markdown(f'<div class="cash-acct">{html.escape(a.name)} ($)</div>', unsafe_allow_html=True)
            links = c_col.container(horizontal=True, horizontal_alignment="right", gap="small", key=f"cashlinks_{a.id}")
            links.button(
                f"**\\{money(float(a.cash or 0))}** available", key=f"usecash_{a.id}", type="tertiary",
                on_click=_set_cash_to_add, args=(a.id, float(a.cash or 0)), disabled=not a.cash,
                help="Uninvested cash in this account. Click to put it in the box below.",
            )
            if has_amount:
                links.button("Clear", key=f"clearcash_{a.id}", type="tertiary", on_click=_set_cash_to_add,
                             args=(a.id, 0.0), help="Sets the box below back to 0.")
            _cash[a.id] = st.number_input(
                f"{md_text(a.name)} ($)", min_value=0.0, step=100.0, key=f"dep_{a.id}", label_visibility="collapsed",
            )
    deposits = {i: _cash.get(i, 0.0) for i in active["id"]}

    st.divider()
    with st.container(key="refresh_box"):  # button with its "Prices as of" line tucked right under it
        _refresh = st.button("🔄 Refresh prices", width="stretch", disabled=not use_internet,
                             help=NET_OFF if not use_internet else
                             "Gets the latest price for every ticker you hold from Yahoo Finance. Quotes may be delayed.")
        _refresh_msg = None
        if _refresh:
            with st.spinner("Refreshing prices..."):
                res = refresh_prices()
            if res["error"]:
                _refresh_msg = f"⚠️ {res['error']}"
            else:
                _refresh_msg = f"✅ Updated {res['updated']} of {res['total']} prices."
                if res["failed"]:
                    _refresh_msg += " No price for " + ", ".join(res["failed"]) + "."
                _refresh_msg = "  \n".join([_refresh_msg, *(f"⚠️ {x}" for x in price_notes(res))])
        st.caption(prices_as_of(short=True), help=f"Source: {prices_source()}")
        if _refresh_msg:
            st.caption(_refresh_msg)
    _watch_folder()
    if use_internet and _flag("check_updates"):
        updates.check_at_start(str(APP_DIR.parent), app_version()[0])
    # Disclaimer, then a divider and the footer, pinned to the bottom of the sidebar (see .st-key-sb_bottom)
    with st.container(key="sb_bottom"):
        st.caption("This app suggests trades only. It never connects to a broker or places orders.")
        with st.container(key="sb_footer"):
            _ver = app_version()[0]
            with st.container(key="sidebar_version", horizontal=True, vertical_alignment="center"):
                st.button(f"Portfolio Manager {'v' + _ver if _ver[:1].isdigit() else _ver}", type="tertiary",
                          help="About this version", key="version_about", on_click=_open_settings_link, args=("settings-about",))
                st.fragment(_update_note, run_every=2 if updates.checking() else None)()
            st.button("Settings", key="open_settings", type="tertiary", icon=":material/settings:", help="Settings",
                      on_click=lambda: st.session_state.update(settings_open=True))
            st.button("Quit", key="quit_btn", type="tertiary", icon=":material/power_settings_new:",
                      help="Stop the app and close its window. Your data is already saved.",
                      on_click=lambda: st.session_state.update(quitting=True))

if st.session_state.get("settings_open"):
    settings_dialog()

if "saved_toast" in st.session_state:
    st.toast(st.session_state.pop("saved_toast"), icon="✅")

if "flash" in st.session_state:
    _kind, _msg = st.session_state.pop("flash")
    (st.success if _kind == "success" else st.warning)(_msg)
    for _w in st.session_state.pop("flash_warnings", []):
        st.warning(_w)

# A key keeps the open tab when a one-time message above the tabs appears or goes away.
# ---- Getting started: setup steps above the tabs, checked off from your data; gone once you're set up ----
def _getting_started() -> None:
    steps = setup_steps()
    required = [x for x in steps if not x["optional"]]
    if all(x["done"] for x in required) or db.get_setting("setup_hidden", "0") == "1":
        return
    nxt = next(x for x in required if not x["done"])
    ss = st.session_state
    if ss.get("gs_view_for") != nxt["key"]:  # the next step changed: show it again
        ss.pop("gs_view", None)
    view = next((x for x in steps if x["key"] == ss.get("gs_view")), nxt)

    def pick(key: str) -> None:
        ss["gs_view"], ss["gs_view_for"] = key, nxt["key"]

    with st.container(key="getting_started"):
        c1, c2 = st.columns([12, 1], vertical_alignment="top")
        c1.markdown('<div class="gs-title">Getting started</div>', unsafe_allow_html=True)
        with c1.container(horizontal=True, gap="small", key="gs_steps"):
            for i, x in enumerate(steps, 1):
                state = "done" if x["done"] else ("current" if x is nxt else "later")
                with st.container(key=f"gstep_{state}_{'on' if x is view else 'off'}_{x['key']}", width="content"):
                    st.button(f"{'✓' if x['done'] else i}\u2002{x['label']}", key=f"gs_step_{x['key']}", type="tertiary",
                              help={"done": "Done", "current": "Next step", "later": "Optional step" if x["optional"] else "Later step"}[state]
                              + ". Show what this step is about.", on_click=pick, args=(x["key"],))
        word = "Next" if view is nxt else ("Done" if view["done"] else "Optional" if view["optional"] else "Later")
        text = view["next"] if view is nxt else (view["done_text"] if view["done"] else view["later_text"])
        c1.markdown(f"**{word}:** {text}")
        if view is not nxt:
            c1.button("Show my current step", key="gs_back", type="tertiary",
                      on_click=lambda: ss.pop("gs_view", None))
        if (view["key"] == "check" and not accounts.empty and db.pending_df().empty
                and db.get_setting("accounts_checked", "1") == "0"):
            c1.button("Accounts look right", key="gs_accounts_ok", on_click=_accounts_checked)
        c2.button("Hide", key="gs_hide", type="tertiary", help="Hide these steps. Bring them back in Settings > About.",
                  on_click=lambda: db.set_setting("setup_hidden", "1"))

_getting_started()


def _conflict_note() -> None:
    """Warn when OneDrive made another copy of the data, until it's gone or hidden."""
    copies = snapshots.conflict_copies()
    seen = "|".join(n for n, _ in copies)
    if not copies or db.get_setting("copies_hidden", "") == seen:
        return
    with st.container(border=True, key="conflict_note"):
        st.warning(f"**There {'is another copy' if len(copies) == 1 else f'are {len(copies)} other copies'} of your data:** "
                   + ", ".join(f"{md_text(n)} (last changed {short_day(f'{d}')})" for n, d in copies)
                   + ". OneDrive makes one when the app is open on two computers at once, and what you changed on the other computer may only be in there. "
                     "Close the app on the other computer, and check that everything here is right before you delete the copy from the data folder "
                     "([⚙️ Settings > About](?go=settings-about) opens it).")
        st.button("Everything is right, hide this", key="conflict_hide", on_click=db.set_setting, args=("copies_hidden", seen))


_conflict_note()

# "Settings" links in messages: write them as markdown links to ?go=settings or ?go=settings-<section>, e.g.
# [⚙️ Settings > Groups](?go=settings-groups). A small script catches clicks on those links and presses
# one of these hidden buttons, which opens Settings at that section without reloading the page.
with st.container(key="settings_links"):
    for _slug in SETTINGS_LINKS:
        st.button(_slug, key="goto_" + _slug.replace("-", "_"), on_click=_open_settings_link, args=(_slug,))
    st.button("theme changed", key="theme_changed")  # pressed by the script, to redraw colors chosen by by_theme()
    # The script is added to the page itself, not run in this frame: Streamlit sometimes rebuilds the
    # frame while the page is open, and click handlers that belong to a removed frame stop working.
    st.iframe("""<script>
const page = window.parent.document;
const setup = () => {
  const d = document;
  // number boxes accept any amount; the +/- buttons still move by their step
  const fix = () => d.querySelectorAll('input[type=number]').forEach(i => { if (i.getAttribute("step") !== "any") i.setAttribute("step", "any"); });
  new MutationObserver(fix).observe(d.body, {subtree: true, childList: true, attributes: true, attributeFilter: ["step"]});
  fix();
  // the computer switched between light and dark: redraw once Streamlit has switched too
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => setTimeout(() => {
    const b = d.querySelector(".st-key-theme_changed button");
    if (b) b.click();
  }, 500));
  d.addEventListener("click", (e) => {
    const t = e.target.closest && e.target.closest('a[href^="?go=tab-"]');
    if (t) {  // jump to a main tab, e.g. ?go=tab-targets
      const name = t.getAttribute("href").slice(8).toLowerCase();
      const tab = [...d.querySelectorAll('.st-key-main_tabs [role=tab]')].find(x => x.textContent.trim().toLowerCase().endsWith(name));  // an icon's name comes first
      if (!tab) return;
      e.preventDefault(); e.stopPropagation();
      tab.click(); tab.scrollIntoView({block: "nearest"});
      return;
    }
    const a = e.target.closest && e.target.closest('a[href^="?go=settings"]');
    if (!a) return;
    e.preventDefault(); e.stopPropagation();
    const key = a.getAttribute("href").slice(4).replace(/-/g, "_");
    const b = d.querySelector(".st-key-goto_" + key + " button");
    if (b) b.click();
  }, true);
};
// Settings can be dragged by its title and resized by its bottom right corner. The box is kept in this browser;
// a double-click on the title puts it back. The styles for [data-box] are with the page's other styles.
const settingsBox = () => {
  const d = document, root = d.documentElement, KEY = "pm-settings-box", GAP = 8, LEAST_W = 560, LEAST_H = 280;
  let box = null;  // {x, y, w, h}; h is null while the height follows the content
  try { box = JSON.parse(localStorage.getItem(KEY)); } catch (e) {}
  if (!box || ![box.x, box.y, box.w].every(Number.isFinite) || !(box.h === null || Number.isFinite(box.h))) box = null;
  const save = () => { try { box ? localStorage.setItem(KEY, JSON.stringify(box)) : localStorage.removeItem(KEY); } catch (e) {} };
  const clamp = (v, low, high) => Math.max(low, Math.min(v, Math.max(low, high)));
  const popup = () => {
    const m = d.querySelector('[data-testid="stDialog"] > div');
    const t = m && m.querySelector('[role="dialog"] > h2');
    const name = t ? t.textContent.trim() : "";  // the title comes a moment after the popup, which should be in place by then
    return m && (name === "" || name === "Settings") ? m : null;
  };
  const show = () => {  // always inside the window, whatever size it has now; a small window keeps the normal popup
    const m = popup();
    if (!m) return;
    const state = innerWidth < LEAST_W + 80 ? "off" : box ? "own" : "normal";
    if (m.dataset.box !== state) m.dataset.box = state;
    if (state !== "own") return;
    const w = clamp(box.w, LEAST_W, innerWidth - 2 * GAP), x = clamp(box.x, GAP, innerWidth - w - GAP);
    const y = clamp(box.y, GAP, innerHeight - Math.min(box.h || LEAST_H, LEAST_H) - GAP), most = innerHeight - y - GAP;
    const px = {x, y, w, most, h: box.h === null ? null : Math.min(Math.max(box.h, LEAST_H), most)};
    for (const k in px) root.style.setProperty("--pm-box-" + k, px[k] === null ? "auto" : Math.round(px[k]) + "px");
  };
  const title = (e, m) => {  // the strip with the title, above the content
    const body = m.querySelector('[role="dialog"] > h2 + div');
    return body && m.contains(e.target) && !e.target.closest("button") && e.clientY < body.getBoundingClientRect().top;
  };
  const corner = (e, m) => {
    const r = m.getBoundingClientRect();
    return m.contains(e.target) && e.clientX > r.right - 18 && e.clientX <= r.right && e.clientY > r.bottom - 18 && e.clientY <= r.bottom;
  };
  d.addEventListener("pointerdown", (e) => {
    const m = popup();
    if (!m || e.button !== 0 || m.dataset.box === "off" || !e.target.closest) return;
    const size = corner(e, m);
    if (!size && !title(e, m)) return;
    e.preventDefault(); e.stopPropagation();
    const r = m.getBoundingClientRect(), from = {x: r.left, y: r.top, w: r.width, h: box ? box.h : null};
    let moved = false;
    const move = (n) => {
      const dx = n.clientX - e.clientX, dy = n.clientY - e.clientY;
      if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return;
      moved = true;
      const w = clamp(from.w + dx, LEAST_W, innerWidth - r.left - GAP), h = clamp(r.height + dy, LEAST_H, innerHeight - r.top - GAP);
      box = size ? {...from, w, h} : {...from, x: clamp(from.x + dx, GAP, innerWidth - from.w - GAP), y: clamp(from.y + dy, GAP, innerHeight - LEAST_H - GAP)};
      show();
    };
    const end = () => {
      removeEventListener("pointermove", move, true);
      ["pointerup", "pointercancel", "blur"].forEach(n => removeEventListener(n, end, true));
      if (!moved) return;
      save();
      const no = (c) => { c.preventDefault(); c.stopPropagation(); };  // letting go outside the popup would count as a click that closes it
      addEventListener("click", no, {capture: true, once: true});
      setTimeout(() => removeEventListener("click", no, true), 0);
    };
    addEventListener("pointermove", move, true);
    ["pointerup", "pointercancel", "blur"].forEach(n => addEventListener(n, end, true));
  }, true);
  d.addEventListener("mousedown", (e) => {  // no text selection while dragging
    const m = popup();
    if (m && m.dataset.box !== "off" && e.target.closest && (corner(e, m) || title(e, m))) e.preventDefault();
  }, true);
  d.addEventListener("dblclick", (e) => {
    const m = popup();
    if (m && m.dataset.box === "own" && e.target.closest && title(e, m)) { box = null; save(); show(); }
  }, true);
  addEventListener("resize", show);
  new MutationObserver(show).observe(d.body, {subtree: true, childList: true});  // it's in place before it's first drawn
  show();
};
if (!page.__pageScript) {
  page.__pageScript = true;
  const s = page.createElement("script");
  s.textContent = "(" + setup + ")();(" + settingsBox + ")()";
  page.head.appendChild(s);
}
</script>""", height=1)
TAB_ICONS = {"Overview": "dashboard", "Sectors": "pie_chart", "Holdings": "account_balance_wallet", "Activity": "receipt_long",
             "Rebalance": "balance", "Targets": "target"}
_tab_labels = {name: f":material/{icon}: {name}" for name, icon in TAB_ICONS.items()}
tab_over, tab_sect, tab_hold, tab_act, tab_dash, tab_targets = st.tabs(
    list(_tab_labels.values()), key="main_tabs", default=_tab_labels.get(st.session_state.get("_start_tab")))

COMBINED_LABEL = "All accounts (combined targets)"

holdings = db.holdings_df()
all_activity = activity.entries()  # read once for every tab
names_by_id = {int(i): n for i, n in zip(accounts["id"], accounts["name"])}
# Value over time: save today's value of every account (the latest values of the day win; unchanged reruns write nothing)
_snap = summary.snapshot_rows(summary.account_summary(accounts, holdings)) if len(accounts) else []
_today = f"{pd.Timestamp.now():%Y-%m-%d}"
if _snap and st.session_state.get("_snap_sig") != (_today, _snap):  # the date too, so a page left open past midnight saves the new day
    _hist = db.history_df()
    if summary.history_changed(_hist[_hist["day"] == _today], _snap):
        db.save_history_day(_today, _snap)
    st.session_state["_snap_sig"] = (_today, _snap)
groups = db.groups_df()
preferred = dict(zip(groups["name"], groups["preferred_symbol"]))



def not_rebalanced_note() -> None:
    st.info(f"{md_text(picked)} isn't rebalanced, so it has no targets or suggested trades. Change that in "
            "[⚙️ Settings > Accounts](?go=settings-accounts), or pick another account in the sidebar.")


# ---------------- rebalance ----------------
with tab_dash:
    tab_heading("Rebalance", picked)
    show_all = picked_id is None
    if len(accounts) and not len(active):
        st.info("No accounts to rebalance yet: every account is marked Not rebalanced. Change that in "
                "[⚙️ Settings > Accounts](?go=settings-accounts).")
    elif not picked_active:
        not_rebalanced_note()

    # Per account data
    _sg = db.symbol_groups_df().dropna(subset=["group"])
    sym_group = dict(zip(_sg["symbol"], _sg["group"]))
    per_acct = {}
    _bought = activity.last_year_buys()
    unassigned_parts = []
    for a in active.itertuples():
        ha = holdings[holdings["account_id"] == a.id]
        acct_tg = (db.get_ticker_targets if a.target_by == "ticker" else db.get_targets)(db.account_scope(a.id))
        ignored = ha.iloc[0:0]
        if min_holding > 0 and len(ha):
            # Small leftovers with no target are left out entirely; anything with a target always counts.
            key_col = ha["symbol"] if a.target_by == "ticker" else ha["group"]
            has_target = key_col.map(lambda k: float(acct_tg.get(k, 0) or 0) > 0)
            small = ha.groupby("symbol")["value"].transform("sum").fillna(0) < min_holding
            ignored = ha[small & ~has_target]
            ha = ha[~(small & ~has_target)]
        if a.target_by != "ticker":
            unassigned_parts.append(ha[ha["group"] == UNASSIGNED])
        if a.target_by == "ticker":
            h = by_ticker(ha)
            tg = db.get_ticker_targets(db.account_scope(a.id))
            pref = {sym: sym for sym in tg}
            g_cur = current_by_group(ha)  # by real group, for the overall view
            g_tg = rollup_ticker_targets(tg, sym_group)
        else:
            h = ha[ha["group"] != UNASSIGNED]
            tg = db.get_targets(db.account_scope(a.id))
            pref = preferred
            g_cur, g_tg = None, tg
        cur = current_by_group(h)
        # A holding with no price counts as $0, which would make its line look empty: no trades until it has one
        no_price = sorted(set(h.loc[~(h["price"].fillna(0) > 0), "symbol"]))
        changes, why, trades = {}, "", symbol_trades({}, h, account=a.name, tax_type=a.tax_type, preferred={})
        if tg and not no_price:
            planned, why = plan_group_trades(cur, tg, cash_in=float(deposits.get(a.id, 0.0)), mode=mode, threshold=threshold,
                                             unit="ticker" if a.target_by == "ticker" else "group")
            changes = fit_min_trade(planned, cur, min_trade)
            if changes and any(0.005 <= abs(v) < min_trade - 0.005 for v in planned.values()):
                why += f" Trades under your {money(min_trade)} minimum are folded into the bigger ones."
            trades = symbol_trades(changes, h, account=a.name, tax_type=a.tax_type, preferred=pref, min_trade=min_trade)
            if a.whole_shares and len(trades):
                trades = whole_share_trades(trades, h, cash_in=float(deposits.get(a.id, 0.0)), min_trade=min_trade, exempt=is_coin)
                why += " Trades are in whole shares, so some cash can be left over."
            _gains = trades["Note"] == GAIN_NOTE
            if _gains.any():  # say what the recorded buys tell about short or long term
                trades.loc[_gains, "Note"] = [term_note(_bought.get((int(a.id), share_class(s)))) for s in trades.loc[_gains, "Symbol"]]
            changes = changes or planned
        per_acct[a.id] = dict(no_price=no_price, changes=changes, why=why, trades=trades,
                              a=a, h=h, cur=cur, tg=tg, pref=pref, ignored=ignored,
                              g_cur=cur if g_cur is None else g_cur, g_tg=g_tg)
    # Every account's trades, also when one account is shown: a wash sale involves two of them
    wash = wash_sales([(v["a"].name, v["a"].tax_type, v["trades"]) for v in per_acct.values()], exempt=is_coin)
    _who = {int(x.id): (x.name, x.tax_type) for x in accounts.itertuples(index=False)}
    _placed = [{**t, "account": _who[t["account_id"]][0], "tax": _who[t["account_id"]][1]} for t in activity.recent_trades() if t["account_id"] in _who]
    wash_placed = wash_sales_placed([(v["a"].name, v["a"].tax_type, v["trades"]) for v in per_acct.values()], _placed, exempt=is_coin)
    unassigned = pd.concat(unassigned_parts) if unassigned_parts else holdings.iloc[0:0]

    _pend = db.pending_df()
    if len(_pend):
        st.warning(f"{count(len(_pend), 'imported holding')} {'has' if len(_pend) == 1 else 'have'} no account, so {'it isn' if len(_pend) == 1 else 'they aren'}'t counted: "
                   + ", ".join(list(dict.fromkeys(_pend["symbol"]))[:12])
                   + f". Move {'it' if len(_pend) == 1 else 'them'} to an account in [⚙️ Settings > Accounts](?go=settings-accounts--pending).")
    if len(unassigned):
        st.warning(
            "These holdings have no group yet, so they are left out of rebalancing: "
            + ", ".join(sorted(set(unassigned["symbol"])))
            + ". Assign them in [⚙️ Settings > Groups](?go=settings-groups), where Suggest groups can fill them in for you."
        )

    # Overall (All accounts only)
    if show_all and len(active):
        with st.container(border=True, key="dsec_overall"):
            st.subheader("Overall: current vs. target")
            all_ticker = bool(per_acct) and all(v["a"].target_by == "ticker" for v in per_acct.values())
            cur_key, tg_key = ("cur", "tg") if all_ticker else ("g_cur", "g_tg")
            unit = "ticker" if all_ticker else "group"
            overall = (pd.concat([v[cur_key] for v in per_acct.values()]).groupby(level=0).sum()
                       if per_acct else pd.Series(dtype=float))
            implied = blended_targets([(float(v[cur_key].sum()), v[tg_key]) for v in per_acct.values() if v[tg_key]])
            # Combined targets (Targets tab > All accounts) win when set; otherwise the mix of each account's targets.
            combined_t = db.get_ticker_targets(COMBINED_SCOPE) if all_ticker else db.get_targets(COMBINED_SCOPE)
            if combined_t:
                overall_t, note = combined_t, "your combined targets"
                tip = f"Your combined targets are on the Targets tab, under {COMBINED_LABEL}."
            else:
                overall_t, note = implied, "each account's targets, weighted by value"
                tip = f"To compare with combined targets instead, set them on the Targets tab, under {COMBINED_LABEL}."
            st.caption(f"Your rebalanced accounts together, by {unit}, compared with {note}.",
                       help=f"Includes {', '.join(active['name'])}. {tip} Trades are suggested per account below.")
            if not all_ticker and any(v["a"].target_by == "ticker" for v in per_acct.values()):
                st.caption("Accounts that target individual tickers are rolled up here by each ticker's group.")
            st.metric("Invested total", money(float(overall.sum())),
                      help="Holdings in the accounts that get rebalanced. Uninvested cash and accounts that aren't "
                           "rebalanced aren't included.")
            if overall.sum() > 0:
                if overall_t:
                    show_allocation(allocation_table(overall, overall_t, threshold), label="Ticker" if all_ticker else "Group")
                else:
                    show_current_only(overall, "Ticker" if all_ticker else "Group")

    # Per account
    all_trades = []
    _held_days = db.holdings_days()
    _newer = activity.newer_trades(_held_days)
    for v in per_acct.values():
        a, h, cur, tg = v["a"], v["h"], v["cur"], v["tg"]
        if picked_id not in (None, a.id):
            continue
        with st.container(border=True, key=f"dsec_acct_{a.id}"):
            tax = TAX_LABEL.get(a.tax_type, "Taxable")
            value = float(cur.sum())
            state = ""  # where the account is now, before any trades
            if v["no_price"]:
                state = " :small[:orange[Price missing]]"
            elif tg and value > 0:
                n_out = int(allocation_table(cur, tg, threshold)["Out of band"].sum())
                state = f" :small[:orange[{n_out} out of band]]" if n_out else " :small[:green[On target]]"
            st.subheader(f"{md_text(a.name)} :gray[· {tax}]{state}", anchor=False)
            add = float(deposits.get(a.id, 0.0))
            cash_note = f"Invested {{{{{money(value)}}}}} · Uninvested cash {{{{{money(float(a.cash or 0))}}}}} (not counted)"
            if add:
                cash_note += f" · Adding {{{{{money(add)}}}}} to this rebalance"
            if len(h) and int(a.id) in _held_days:
                cash_note += f" · Holdings updated {short_day(_held_days[int(a.id)])}"
            # the cash line sits level with the Groups / Individual tickers choices (below them in a narrow window)
            with st.container(horizontal=True, vertical_alignment="bottom", horizontal_alignment="distribute"):
                with st.container(width="content"):
                    target_by_radio(int(a.id), a.target_by, "dash")
                st.caption(amount_note(cash_note), unsafe_allow_html=True, width="content")
            if int(a.id) in _newer:
                show_newer_trades(_newer[int(a.id)], _held_days[int(a.id)])
            ign = v["ignored"]
            if len(ign):
                ign = ign.groupby("symbol")["value"].sum().fillna(0).sort_values(ascending=False)
                st.caption(amount_note(f"Ignored (under {money(min_holding)}, no target): "
                                       + ", ".join(f"{sym} {{{{{money(val)}}}}}" for sym, val in ign.items())
                                       + ". Change this in [⚙️ Settings > Rebalancing](?go=settings-rebalancing--min-holding)."),
                           unsafe_allow_html=True)
            if add > float(a.cash or 0) + 0.005:
                st.warning(f"You're adding {money(add)}, more than the {money(float(a.cash or 0))} cash in this account. "
                           "Deposit the difference before placing the buys.")
            label = "Ticker" if a.target_by == "ticker" else "Group"
            if not tg:
                st.warning(f"No {'ticker' if a.target_by == 'ticker' else 'group'} targets set for this account yet. "
                           "Set them on the Targets tab to get trade suggestions.")
                if value > 0:
                    show_current_only(cur, label)
                continue
            if v["no_price"]:
                st.warning(f"No price for {', '.join(v['no_price'])}, so {'it counts' if len(v['no_price']) == 1 else 'they count'} "
                           "as $0 here and the percentages are off. Trades are held back until there's a price: use "
                           "**Refresh prices** in the sidebar, or enter one on the Holdings tab.".replace("$", "\\$"))
                show_current_only(cur, label)
                continue
            changes, why, trades = v["changes"], v["why"], v["trades"]
            if value > 0 or len(trades):
                after = values_after(cur, trades) if len(trades) else None
                show_allocation(allocation_table(cur, tg, threshold, after=after),
                                label="Ticker" if a.target_by == "ticker" else "Group")
                if after is not None:
                    st.caption("The → columns show where each line is now and where it would land if you place every suggested trade below.")
            st.markdown(f"**Suggestion:** {why}".replace("$", "\\$"))
            if mode == "deposits" and value > 0:
                line_prices = None
                if a.whole_shares:
                    _price = dict(zip(h["symbol"], h["price"]))
                    line_prices = {k: _price.get(s) if s and not is_coin(s) else None for k, s in ((k, buy_pick(k, h, v["pref"])) for k in tg)}
                show_cash_needed(a, cur, tg, threshold, line_prices)
            if a.target_by == "ticker" and len(trades):
                # trades were planned per ticker; show each ticker's real group
                trades["Group"] = trades["Symbol"].map(lambda x: sym_group.get(x, UNASSIGNED))
            for w in wash:
                if a.name in (w["seller"], w["buyer"]):
                    show_wash_sale(w, selling=a.name == w["seller"])
                    side, other = ("SELL", f"{w['buyer']} buys") if a.name == w["seller"] else ("BUY", f"{w['seller']} sells")
                    trades.loc[(trades["Symbol"].map(share_class) == share_class(w["symbol"])) & (trades["Action"] == side), "Note"] = \
                        f"Possible wash sale: {other} {w['symbol']}."
            for w in wash_placed:
                if a.name == w["account"]:
                    trades.loc[(trades["Symbol"].map(share_class) == share_class(w["symbol"])) & (trades["Action"] == w["action"]), "Note"] = show_wash_sale_placed(w)
            if any(a.name in (w["seller"], w["buyer"]) for w in wash) or any(a.name == w["account"] for w in wash_placed):
                st.caption(WASH_LIMITS)
            if len(trades):
                show_trades(trades, show_gain=a.tax_type == "taxable", whole_shares=bool(a.whole_shares))  # gains only matter in taxable accounts
                buys = trades.loc[trades["Amount ($)"] > 0, "Amount ($)"].sum()
                sells = abs(trades.loc[trades["Amount ($)"] < 0, "Amount ($)"].sum())
                st.caption(amount_note(f"Buys {{{{{money(buys)}}}}} · Sells {{{{{money(sells)}}}}}"), unsafe_allow_html=True)
                all_trades.append(trades)
            elif changes:
                st.caption("All suggested trades are below your minimum trade size" + (" or one whole share." if a.whole_shares else "."))

    if all_trades:
        combined_trades = pd.concat(all_trades, ignore_index=True)
        st.download_button(
            "Download suggested trades (CSV)",
            combined_trades.to_csv(index=False).encode(),
            file_name=f"suggested_trades{_file_tag}_{pd.Timestamp.today():%Y-%m-%d}.csv",
            mime="text/csv",
        )


# ---------------- overview ----------------
# Drawn after the Rebalance tab so it can use the same drift results (per_acct); it still shows first.
with tab_over:
    import html as _html
    tab_heading("Overview")
    goal_accts = accounts[accounts["goal_amount"].fillna(0).astype(float) > 0]  # savings goals: any account with a goal amount
    if not len(accounts):
        st.info("No accounts yet. Import a holdings file in [⚙️ Settings > Import](?go=settings-import), "
                "or add accounts in [⚙️ Settings > Accounts](?go=settings-accounts).")
    else:
        _sum = summary.account_summary(accounts, holdings)
        # What to act on first: which accounts have drifted (same results and threshold as the Rebalance tab)
        _ignored = {(i, s) for i, v in per_acct.items() for s in v["ignored"]["symbol"]}
        _unpriced = [(r.account, r.symbol) for r in holdings[~(holdings["price"].fillna(0) > 0)].itertuples()
                     if (r.account_id, r.symbol) not in _ignored]
        if _unpriced:
            st.warning("No price for " + ", ".join(f"{s} ({n})" for n, s in _unpriced[:8])
                       + (f" and {len(_unpriced) - 8} more" if len(_unpriced) > 8 else "")
                       + ", so the totals here are too low. Use **Refresh prices** in the sidebar, or enter a price on the Holdings tab.")
        _off = summary.out_of_band_accounts([(v["a"].name, v["cur"], v["tg"]) for v in per_acct.values() if not v["no_price"]], threshold)
        if _off:
            _pick = "" if picked_id is None else " (choose All accounts in the sidebar)"
            _are = "1 account is" if len(_off) == 1 else f"{len(_off)} accounts are"
            st.warning(f"{_are} out of balance: {', '.join(md_text(x) for x in _off)}. "
                       f"See the suggested trades on the [Rebalance tab](?go=tab-rebalance){_pick}.")
        elif any(v["tg"] and float(v["cur"].sum()) > 0 and not v["no_price"] for v in per_acct.values()):
            st.caption(f"Every account with targets is within ±{threshold:g} pts. Trades are on the "
                       "[Rebalance tab](?go=tab-rebalance).")
        # With savings goals, All accounts and Savings goals sit side by side at the same height (total above the
        # account list, as half the width is too tight for both); without any, All accounts has the full width.
        _split = len(goal_accts) > 0
        _all_col, _goal_col = st.columns(2) if _split else (st.container(), None)
        with _all_col, st.container(border=True, key="dsec_all", height="stretch" if _split else "content"):
            st.subheader("All accounts [⚙️](?go=settings-accounts \"Set up your accounts\")", anchor=False)
            left, right = (st.container(), st.container()) if _split else st.columns([2, 3], vertical_alignment="top")
            with left:
                st.metric("Total value", money(_sum["total"]),
                          help="Every account, including savings goals and accounts that aren't rebalanced, "
                               "plus uninvested cash.")
                _days = summary.total_series(db.history_df())
                if len(_days) > 1:  # the change since the last saved day, as at the top of Value over time
                    _last = summary.hover_lines(_days.tail(2)).iloc[-1]
                    with st.container(key="total_change"):
                        st.caption(f"{colored_change(_last['prev'])} {_last['label'].replace('From', 'from')}", unsafe_allow_html=True)
                with st.container(key="total_split"):
                    st.caption(amount_note(f"Invested {{{{{money(_sum['invested'])}}}}} · Cash {{{{{money(_sum['cash'])}}}}}"), unsafe_allow_html=True)
            with right:
                lines = []
                for r in _sum["rows"]:
                    tag = " <span class='acct-tag'>Not rebalanced</span>" if r["excluded"] else ""
                    tip = _html.escape(", ".join(r["symbols"]), quote=True)
                    _cls = "acct-line acct-picked" if r["id"] == picked_id else "acct-line"  # the one picked in the sidebar stands out
                    lines.append(f"<div class='{_cls}' title='{tip}'><span>{_html.escape(r['name'])}{tag}</span>"
                                 f"<span class='acct-val'><span>{money(r['value'])}</span>"
                                 f"<span class='acct-pct'>{r['pct']:.0f}%</span></span></div>")
                st.html("<style>"
                        ".acct-lines{font-size:.9rem}"
                        ".acct-line{display:flex;justify-content:space-between;gap:1rem;padding:.25rem 0;"
                        "border-bottom:1px solid rgba(128,128,128,.15)}"
                        ".acct-line:last-child{border-bottom:none}"
                        ".acct-picked{font-weight:600}"
                        ".acct-val{display:flex;gap:.75rem;font-variant-numeric:tabular-nums;white-space:nowrap}"
                        ".acct-pct{width:2.5rem;text-align:right;opacity:.75}"
                        ".acct-tag{opacity:.55;font-size:.75rem;margin-left:.4rem}"
                        "</style><div class='acct-lines'>" + "".join(lines) + "</div>")
            _pend_o = db.pending_df()
            if len(_pend_o):
                st.caption(f"{count(len(_pend_o), 'imported holding')} waiting for an account {'isn' if len(_pend_o) == 1 else 'aren'}'t counted. Sort {'it' if len(_pend_o) == 1 else 'them'} in "
                           "[⚙️ Settings > Accounts](?go=settings-accounts--pending).")

    if len(accounts):
        value_history_box()
        dividend_box()

    # Savings goals, beside All accounts. Values come from the All accounts summary so both boxes agree.
    if len(goal_accts):
        _sum_by_id = {r["id"]: r for r in _sum["rows"]}
        with _goal_col, st.container(border=True, key="dsec_goals", height="stretch"):
            st.subheader("Savings goals [⚙️](?go=settings-accounts--goals \"Set your savings goals\")", anchor=False)
            for a in goal_accts.itertuples():
                row = _sum_by_id.get(int(a.id), {})
                value = row.get("value", 0.0)
                gp = goal_progress(value, a.goal_amount, a.goal_date)
                with st.container():
                    label = a.goal_name if isinstance(a.goal_name, str) and a.goal_name.strip() else a.name
                    num = f" ({a.number})" if isinstance(a.number, str) and a.number else ""
                    st.metric(f"{label}{num}", money(value), help=", ".join(row.get("symbols", [])) or None)
                    st.progress(gp["pct"], text=f"{gp['pct']*100:.0f}% of {money(a.goal_amount)}")
                    _gs = summary.goal_state(gp, a.goal_date)
                    _left = f"<b class='amt'>{money(gp['remaining'])}</b>"  # amounts stand out, the words around them are faded
                    _date = pd.to_datetime(a.goal_date, errors="coerce") if a.goal_date else pd.NaT
                    _by = str(a.goal_date) if pd.isna(_date) else f"{_date:%b} {_date.day}, {_date.year}"
                    _by = f"<span style='white-space:nowrap'>{_html.escape(_by)}</span>"
                    if _gs == "reached":
                        st.caption("Goal reached.")
                    else:
                        _right = f"{_left} <span class='dim'>to go</span>"  # under the right end of the bar, the rest beside it
                        if _gs == "monthly":
                            _note = (f"<b class='amt'>{money(gp['per_month'])}/month</b> "
                                     f"<span class='dim'>for {gp['months_left']} month{'' if gp['months_left'] == 1 else 's'} to reach it by {_by}</span>")
                        elif _gs == "due_this_month":
                            _note, _right = "", f"{_left} <span class='dim'>to go by {_by}</span>"
                        elif _gs == "passed":
                            _note = (f"<span class='dim'>The goal date ({_by}) has passed: set a new one in "
                                     "[⚙️ Settings > Accounts](?go=settings-accounts--goals).</span>")
                        else:
                            _note = ("<span class='dim'>Add a goal date in "
                                     "[⚙️ Settings > Accounts](?go=settings-accounts--goals) to see the monthly amount needed.</span>")
                        _note = f"<span class='goal-line'>{_note and f"<span class='goal-note'>{_note}</span>"}<span class='goal-left'>{_right}</span></span>"
                        st.caption(_note.replace("$", "\\$"), unsafe_allow_html=True)

# ---------------- sectors ----------------
with tab_sect:
    tab_heading("Sectors", picked)
    show_sectors(holdings, accounts if picked_id is None else accounts[accounts["id"] == picked_id],
                 "all accounts" if picked_id is None else picked)

# ---------------- holdings ----------------
def _holdings_tab() -> None:
    """The holdings of the account picked in the sidebar, to edit, or those of all accounts together, to look at."""
    acct_id, acct_name = picked_id, picked
    tab_heading("Holdings", picked)
    if acct_id is not None:
        help_note("To import a CSV, use [⚙️ Settings > Import](?go=settings-import). A row with symbol CASH sets the account's uninvested cash (shown in [⚙️ Settings > Accounts](?go=settings-accounts)) "
                  "instead of becoming a holding.", "About Holdings")
    _every = db.holdings_df()
    _small = summary.small_prices(_every if acct_id is None else _every[_every["account_id"] == acct_id])
    h = summary.combine_holdings(_every) if acct_id is None else db.holdings_df(acct_id)
    _in = [acct_id] if acct_id is not None else [int(i) for i in accounts["id"]]
    _divs = summary.as_held(activity.dividends(*_in), set(h["symbol"]))
    h["dividends"] = [_divs.get(x, 0.0) for x in h["symbol"]]
    _sold = summary.as_held(activity.sold(*_in), set(h["symbol"]))
    h = h.join(summary.total_return(h, _divs, _sold))
    _group_of = dict(zip(_every["symbol"], _every["group"]))
    _tried = st.session_state.setdefault("names_tried", set())  # once per session, even if Yahoo can't be reached
    _todo = [x for x in ticker_names.missing(_every, acct_id) if (x, _group_of[x]) not in _tried] if use_internet else []
    if _todo:
        _tried.update((x, _group_of[x]) for x in _todo)
        with st.spinner(f"Looking up the name{'' if len(_todo) == 1 else 's'} of {count(len(_todo), 'ticker')}..."):
            ticker_names.look_up(_every, _todo)
    h["name"] = h["symbol"].map(ticker_names.names(_every))
    h["shares"] = h["shares"].round(10)  # shown in full, so without a sum's stray digits (0.30000000000000004)
    if len(h):
        _r = summary.account_return(h, _divs, _sold)
        _ret, _left_out = _r["text"], _r["left_out"]
        _note = f"Value {{{{{money(float(h['value'].sum()))}}}}}"
        _line = amount_note(_note)
        if _ret:
            _line += "<span class='dim'> · Total return </span><b>" + colored_change(_ret).replace("$", r"\$") + "</b>"
            _parts = [f"{{{{{summary.signed(_r['realized'])}}}}} from shares you sold"] if _r["realized"] else []
            if _r["dividends"]:
                _parts.insert(0, f"{{{{{money(_r['dividends'])}}}}} of it dividends")
            if _parts:
                _line += amount_note(", " + " and ".join(_parts))
            if _r["closed"]:
                _line += amount_note(f" (with {_few(_r['closed'])}, sold completely)")
            if _left_out:
                _line += amount_note(f" (without {_few(_left_out)}: no price or average cost)")
        st.markdown(_line, unsafe_allow_html=True)
        if _r["unknown"]:
            st.caption(f"Some sells of {_few(_r['unknown'])} have no realized gain on the [Activity tab](?go=tab-activity), so Total return leaves them out.")
    elif acct_id is None:
        st.info("No holdings yet. Import them in [⚙️ Settings > Import](?go=settings-import), or pick an account in the sidebar to add them here.")
        return
    _unused = [c for c in ("dividends", "realized") if not any(h[c])]  # columns this account has nothing for
    _by, _big_first, _filter = "Value", True, ""
    _hidden = hidden_columns()
    with st.container(horizontal=True, vertical_alignment="center", key="hold_sort_row"):
        if len(h) > 1:  # the table can't sort by its headers, as rows can be added to it
            _sorts = [x for x in summary.HOLDING_SORTS if summary.HOLDING_SORTS[x] not in _unused]
            if st.session_state.get("hold_sort", _by) not in _sorts:
                st.session_state["hold_sort"] = _by  # sorted by a column this account doesn't have
            st.markdown("Sort by", width="content")
            _by = st.selectbox("Sort by", _sorts, key="hold_sort", label_visibility="collapsed", width=160)
            _is_text = _by in ("Symbol", "Name")
            _way = st.selectbox("Order", ["A to Z", "Z to A"] if _is_text else ["Highest first", "Lowest first"],
                                key=f"hold_way_{'text' if _is_text else 'number'}", label_visibility="collapsed", width=160)
            _big_first = _way in ("Highest first", "Z to A")
            _filter = st.text_input("Filter", key=f"hold_filter_{acct_id or 'all'}", placeholder="Filter by ticker, name or group",
                                    label_visibility="collapsed", icon=":material/search:", width=270).strip()
        with st.container(horizontal=True, horizontal_alignment="right", width="stretch"), \
                st.popover("Columns", icon=":material/view_column:", width="content", key="hold_cols"):
            for _c, _label in HOLDING_COLUMNS.items():
                if _c not in _unused:
                    st.checkbox(_label, value=_c not in _hidden, key=f"hold_col_{_c}", on_change=_save_column, args=(_c,))
            st.caption("Symbol and Shares always show. Hidden columns keep their values.")
    h = summary.sort_holdings(h, _by, _big_first)
    h = h[[c for c in ("symbol", "name", "shares", "price", "avg_cost", "value", "dividends", "realized", "gain_text", "pct_text", "accounts")
           if c in h and c not in _unused]].reset_index(drop=True)
    _match = summary.matches_filter(_filter, h["symbol"], h["name"], h["symbol"].map(_group_of))
    _rest = h[~_match]  # filtered out: not in the table, but still saved with it
    if len(_rest):
        if not _match.any():
            st.info("No holdings match this filter. Clear it to see them all.")
            return
        st.caption(f"Showing {int(_match.sum())} of {len(h)} holdings. The amounts above are for all of them.")
        h = h[_match].reset_index(drop=True)
    _up, _down = f"color: {by_theme('#15803d', '#4ade80')}", f"color: {by_theme('#dc2626', '#f87171')}"
    # A coin can cost less than a cent. A number column has one format for all its rows, so $0.0045 and $300.00 need text
    _price_column = (lambda label, **kw: st.column_config.TextColumn(label, alignment="right", validate=summary.PRICE_TYPED, **kw)) \
        if _small and acct_id is not None else (lambda label, **kw: st.column_config.NumberColumn(label, min_value=0.0, format="dollar" if acct_id is not None else None, **kw))
    _tiny, _wide = summary.tiny_shares(h["shares"]), summary.price_width(h["price"], h["avg_cost"])  # a tiny count is text too, or it shows as 3.9e-7
    _columns = {
        "symbol": st.column_config.TextColumn("Symbol", required=True),
        "name": st.column_config.TextColumn("Name", width=140, help="From a built-in list, or looked up on Yahoo Finance."),
        "shares": (st.column_config.TextColumn("Shares", alignment="right", validate=r"^(\d[\d,]*\.?\d*|\.\d+)?$", width=max(120, summary.shares_width(h["shares"]) or 0)) if _tiny and acct_id is not None else
                   st.column_config.NumberColumn("Shares", min_value=0.0, format=None if _tiny else "%.12g", width=summary.shares_width(h["shares"]))),
        "price": _price_column("Price", width=_wide),
        "avg_cost": _price_column("Avg cost", width=_wide, help="Per share. Optional. Used to estimate taxable gains and for Total return."),
        "value": st.column_config.NumberColumn("Value", format="dollar",
                                               help="Shares × price. Updates after each change."),
        "dividends": st.column_config.NumberColumn("Dividends", format="dollar", help="The dividends on the Activity tab for "
                                                   "this ticker in this account. They're included in Total return."),
        "realized": st.column_config.NumberColumn("Realized", format="dollar", help="The realized gain or loss of the shares you've sold, "
                                                  "from the sells on the Activity tab. It's included in Total return."),
        "gain_text": st.column_config.TextColumn(
            "Total return", alignment="right",
            help="Value now minus what you paid (shares × average cost), plus the dividends and the realized gains of sells on the "
                 "Activity tab. Blank without a price or an average cost."),
        "pct_text": st.column_config.TextColumn(
            "Return %", alignment="right", help="Total return as a percent of what you paid, for the shares you have and the ones you sold."),
    }
    _colored = (["gain_text", "pct_text"], lambda v: _up if str(v).startswith("+") else _down if str(v).startswith("−") else "")
    if acct_id is None:
        _columns["accounts"] = st.column_config.TextColumn("Accounts")
        st.dataframe(h.style.map(_colored[1], subset=_colored[0]).format(summary.price_text, subset=["price", "avg_cost"], na_rep="").format(summary.count_text, subset=["shares"] if _tiny else [], na_rep=""), key="hold_all", height="content", hide_index=True, width="stretch",
                     column_order=[c for c in h.columns if c not in _hidden], column_config=_columns)
        st.caption("The same ticker in several accounts is added up here. To change holdings, pick an account in the sidebar.")
        return

    _shown = h.assign(**{c: [None if pd.isna(x) else summary.price_text(x) for x in h[c]] for c in ("price", "avg_cost")}) if _small else h
    if _tiny:
        _shown = _shown.assign(shares=[None if pd.isna(x) else summary.count_text(x) for x in h["shares"]])

    def _save_holdings(e: pd.DataFrame) -> str:
        if _small:
            e = e.assign(price=summary.typed_prices(e["price"], h["price"]), avg_cost=summary.typed_prices(e["avg_cost"], h["avg_cost"]))
        if _tiny:
            e = e.assign(shares=summary.typed_prices(e["shares"], h["shares"], summary.count_text))
        e = pd.concat([x[["symbol", "shares", "price", "avg_cost"]] for x in (_rest, e) if len(x)] or [e], ignore_index=True)
        return f"Saved {count(db.replace_holdings(acct_id, e), 'holding')} for {acct_name}."

    def _check_holdings(e: pd.DataFrame) -> str | None:
        e = e[~(_blank(e["symbol"]) & e["shares"].isna())]  # empty rows are ignored (not saved)
        if _blank(e["symbol"]).any():
            return "give the new row a symbol."
        if e["shares"].isna().any():
            return "enter a share count (for CASH, the dollar amount)."
        _there = set(_rest["symbol"]) & set(e["symbol"].astype(str).str.strip().str.upper())
        if _there:
            return f"{min(_there)} is already in this account, but the filter hides it. Clear the filter to change it."
        return _listed_twice(e["symbol"])

    autosave_editor(
        _shown, f"hold_edit_{acct_id}_{_by}_{_big_first}_{_small}_{_tiny}_{_filter}",  # edits are kept by row number, so another order or filter needs a new table
        height="content",
        column_order=[c for c in h.columns if c not in _hidden],  # hidden ones stay in the data, so saving keeps them
        save=_save_holdings,
        check=_check_holdings,
        row_id="symbol",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        column_config=_columns,
        colored=_colored,
        disabled=["name", "value", "dividends", "realized", "gain_text", "pct_text"],
    )
    st.caption("Changes save automatically. To update prices, use **Refresh prices** in the sidebar.")


with tab_hold:
    if accounts.empty:
        tab_heading("Holdings")
        st.info("Add an account in [⚙️ Settings > Accounts](?go=settings-accounts) first.")
    else:
        _holdings_tab()

# ---------------- activity ----------------
REPLACE_HELP = "It's the same one, and the file is right: your entry takes what the file has. Anything the file leaves blank stays as you have it."
REPEAT_COLUMNS = {"day": "Date", "amount": "Amount", "symbol": "Ticker", "note": "Note", "shares": "Shares", "gain": "Realized gain"}


def repeat_changes(r: dict) -> str:
    """What replacing would change, as a Markdown table: your entry beside the file's (see activity.repeats)."""
    def show(k: str, v) -> str:
        if v is None or v == "":
            return "*blank*"
        if k == "day":
            return f"{pd.Timestamp(v):%b} {pd.Timestamp(v).day}, {pd.Timestamp(v).year}"
        if k in ("amount", "gain"):
            return md_text(("−" if v < 0 else "") + money(abs(v)))
        return md_text(f"{v:.12g}" if k == "shares" else " ".join(str(v).split()))  # a line break would end the table
    return "\n".join(["| | Yours | File |", "|---|---|---|",
                      *(f"| {name} | {show(k, r['like'][k])} | {show(k, r['changes'][k])} |" for k, name in REPEAT_COLUMNS.items() if k in r["changes"])])


def _ask_repeats(names: dict[int, str]) -> None:
    """Imported entries that may repeat one that's here: the same amount, a few days apart."""
    ask = [r for r in activity.repeats() if int(r["account_id"]) in names]
    twins = [int(r["id"]) for r in ask if r["like"]]
    if len(twins) > 1:
        with st.container(border=True, key="act_repeat_all"):
            st.markdown(f"**{len(twins)} entries** in the file look like ones you have, with the date moved by a few days. "
                        "They don't count until you answer, together here or one by one below.")
            with st.container(horizontal=True):
                st.button(f"Same ones, leave all {len(twins)} out", key="rep_same_all", on_click=activity.answer_repeats, args=(twins, True))
                if any(r["changes"] for r in ask if r["like"]):
                    st.button(f"Replace all {len(twins)} with the file's", key="rep_replace_all", on_click=activity.replace_repeats, args=(twins,), help=REPLACE_HELP)
                st.button(f"Add all {len(twins)} too", key="rep_add_all", on_click=activity.answer_repeats, args=(twins, False))
    most = 5  # one by one; the next ones follow as these are answered
    for r in ask[:most]:
        what, d = activity.TYPES[r["type"]].lower(), pd.Timestamp(r["day"])
        trade, coins = r["type"] in activity.TRADES, bool(r["symbol"] and r["shares"]) and r["type"] in activity.FLOWS
        if trade or coins:
            what += f" of {r['shares']:.12g} {md_text(r['symbol'])}" if r["shares"] else f" of {md_text(r['symbol'])}"
        elif r["symbol"]:
            what += f" from {md_text(r['symbol'])}"
        text = f"The file has {'' if r['type'] == 'interest' else 'a '}{what} {'for' if trade else 'worth' if coins else 'of'} **{md_text(money(r['amount']))}** in {md_text(names[int(r['account_id'])])} on {d:%b} {d.day}, {d.year}."
        if r["like"]:
            e = pd.Timestamp(r["like"]["day"])
            text += f" You already have one on {e:%b} {e.day}, {e.year}. Is it the same {'trade' if trade else 'money' if r['type'] in activity.FLOWS else 'one'}?"
        else:
            text += " It looked like one you had, which isn't here any more. Should it be added?"
        with st.container(border=True, key=f"act_repeat_{r['id']}"):
            st.markdown(text)
            if r["changes"]:
                st.markdown(repeat_changes(r))
            with st.container(horizontal=True):
                st.button("Same one, leave it out" if r["like"] else "Leave it out", key=f"rep_same_{r['id']}", on_click=activity.answer_repeats, args=([int(r["id"])], True))
                if r["changes"]:
                    st.button("Replace mine with the file's", key=f"rep_replace_{r['id']}", on_click=activity.replace_repeats, args=([int(r["id"])],),
                              help=REPLACE_HELP)
                st.button("Add it too" if r["like"] else "Add it", key=f"rep_add_{r['id']}", on_click=activity.answer_repeats, args=([int(r["id"])], False))
    if len(ask) > most:
        st.caption(f"And {len(ask) - most} more, which show here as you answer these.")


def _ask_gains(names: dict[int, str]) -> None:
    """Sells whose realized gain is different in a newer gain/loss report."""
    ask = [x for x in gains.changed() if x["account_id"] in names and picked_id in (None, x["account_id"])]
    if not ask:
        return
    with st.container(border=True, key="act_gains"):
        st.markdown(f"Robinhood's report has a different realized gain for **{count(len(ask), 'sell')}**, as when a later wash sale changed it. "
                    "Tick the ones to change to the report's.")
        t = pd.DataFrame([{"Use the report's": True, "Date": pd.Timestamp(x["day"]), "Account": names[x["account_id"]], "Ticker": x["symbol"],
                           "Yours": x["was"], "In the report": x["gain"]} for x in ask])
        e = st.data_editor(t, hide_index=True, width="stretch", key="gains_ask_" + "_".join(f"{x['id']}:{x['gain']}" for x in ask)[:200],
                           disabled=[c for c in t if c != "Use the report's"],
                           column_config={"Date": st.column_config.DateColumn(format="MMM D, YYYY"),
                                          **{c: st.column_config.NumberColumn(format="dollar") for c in ("Yours", "In the report")}})
        use = [x["id"] for x, yes in zip(ask, e["Use the report's"]) if yes]
        label = "Keep all of mine" if not use else f"Use the report's for {count(len(use), 'sell')}" + (", keep the rest" if len(use) < len(ask) else "")
        st.button(label, key="gains_answer", type="primary", on_click=gains.answer, args=([x["id"] for x in ask], use),
                  help="You can take a change back with Undo the last import in Settings > Import.")


def _ask_unexplained(names: dict[int, str]) -> None:
    """Money an import brought or took that no entry explains, such as a deposit that's still pending."""
    def answer(u: dict, key: str, kind: str | None) -> None:
        activity.explain(u["account_id"], u["day"], kind, st.session_state.get(f"{key}_amount") or abs(u["amount"]), st.session_state.get(f"{key}_day"))

    for u in [u for u in activity.unexplained(all_activity) if u["account_id"] in names and picked_id in (None, u["account_id"])][:5]:
        came, d, key = u["amount"] > 0, pd.Timestamp(u["day"]), f"moved_{u['account_id']}_{u['day']}"
        with st.container(border=True, key=key):
            st.markdown(f"The import on {d:%b} {d.day} left **{md_text(names[u['account_id']])}** with about **{md_text(money(abs(u['amount'])))}** "
                        f"{'more' if came else 'less'} than its trades, cash and entries here explain. Was it a {'deposit' if came else 'withdrawal'}?")
            with st.container(horizontal=True, vertical_alignment="bottom"):
                st.number_input("Amount ($)", min_value=0.01, value=abs(u["amount"]), step=1.0, key=f"{key}_amount", width=160,
                                help="Enter the exact amount if you know it. Then the app recognizes it when your activity file lists it later.")
                st.date_input("Date", value=d.date(), max_value=d.date(), key=f"{key}_day", width=160)
                st.button("Yes, add a deposit" if came else "Yes, add a withdrawal", key=f"{key}_yes", on_click=answer, args=(u, key, "deposit" if came else "withdrawal"))
                st.button("It was a transfer between my accounts", key=f"{key}_transfer", on_click=answer, args=(u, key, "transfer_in" if came else "transfer_out"),
                          help="Adds this account's side. Record the other account's side too.")
                st.button("No", key=f"{key}_no", on_click=answer, args=(u, key, None), help="Nothing is added, and it isn't asked again.")


def _activity_tab() -> None:
    tab_heading("Activity", picked)
    ids = dict(zip(accounts["name"], accounts["id"].astype(int)))
    names = {v: k for k, v in ids.items()}
    acct_id, _all_names = picked_id, list(ids)
    acts = all_activity if acct_id is None else all_activity[all_activity["account_id"] == acct_id]
    acts = acts[acts["account_id"].isin(names)].reset_index(drop=True)  # a deleted account's entries only count in the graph
    help_note("Money you add, take out or earn, and trades and fees. Import it with an activity CSV in [⚙️ Settings > Import](?go=settings-import), or add it "
               "here.\n\nDeposits, withdrawals and transfers let the Value over time graph show what your investments did without them. "
              "Buys and sells are only a record: your shares come from Holdings.", "About Activity")

    _ask_repeats(names)
    _ask_unexplained(names)
    _ask_gains(names)
    this_year = pd.Timestamp.now().year
    years = sorted({int(d[:4]) for d in acts["day"]} | {this_year}, reverse=True)
    kind_pick, year_pick, _filter = "All types", "All years", ""
    kind_options = ["All types", *activity.TYPES]
    kind_options.insert(kind_options.index("sell") + 1, "no_gain")  # to find the ones to fill in
    kind_options += ["repeats", "typed"]
    if len(acts):
        for key, all_, options in (("act_type_pick", kind_pick, kind_options), ("act_year_pick", year_pick, ["All years", *years])):
            if st.session_state.get(key, all_) not in options:
                st.session_state[key] = all_  # that year's last entry is gone, or another account was picked
        c1, c2, c3 = st.columns([1.3, 1, 2])
        kind_pick = c1.selectbox("Show type", kind_options, key="act_type_pick", label_visibility="collapsed",
                                 format_func=lambda k: {"no_gain": "Sells with no realized gain", "repeats": "Possible repeats", "typed": "Added by you", **activity.TYPES}.get(k, k))
        year_pick = c2.selectbox("Show year", ["All years", *years], key="act_year_pick", label_visibility="collapsed")
        _filter = c3.text_input("Filter", key=f"act_filter_{acct_id or 'all'}", placeholder="Filter by ticker, type, account or note",
                                label_visibility="collapsed", icon=":material/search:").strip()
    year = None if year_pick == "All years" else year_pick
    t = activity.totals(acts, year)
    line = [f"{year_pick}: Deposits {{{{{money(t['deposit'])}}}}}", f"Withdrawals {{{{{money(t['withdrawal'])}}}}}"]
    if acct_id is not None and (t["transfer_in"] or t["transfer_out"]):  # they cancel out in All accounts
        line += [f"Transfers in {{{{{money(t['transfer_in'])}}}}}", f"Transfers out {{{{{money(t['transfer_out'])}}}}}"]
    line += [f"Dividends {{{{{money(t['dividend'])}}}}}", f"Interest {{{{{money(t['interest'])}}}}}"]
    if t["fee"]:
        line.append(f"Fees {{{{{money(t['fee'])}}}}}")
    st.markdown(amount_note(" · ".join(line)), unsafe_allow_html=True)
    gain, unknown = activity.realized(acts, year)
    if gain is not None or unknown:
        text = f"<span class='dim'>{year_pick}: Realized gain </span>" + (f"<b>{colored_change(summary.signed(gain))}</b>" if gain is not None else "<span class='dim'>not known</span>")
        if acct_id is None and gain is not None:  # only the taxable part matters for taxes
            tax = acts["account_id"].map(dict(zip(accounts["id"], accounts["tax_type"])))
            parts = {label: activity.realized(acts[tax == key], year)[0] for key, label in (("taxable", "taxable"), ("traditional", "Traditional"), ("roth", "Roth"))}
            parts = {k: v for k, v in parts.items() if v is not None}
            if len(parts) > 1:
                text += amount_note(" (" + ", ".join(f"{k} {{{{{summary.signed(v)}}}}}" for k, v in parts.items()) + ")")
            else:
                text += amount_note(f" ({next(iter(parts))})")
        if unknown:
            text += amount_note(f" · {unknown} sell{'s' if unknown > 1 else ''} with no realized gain")
        st.markdown(text.replace("$", r"\$").replace(r"\\$", r"\$"), unsafe_allow_html=True)

    n = st.session_state.get("act_add_n", 0)  # a new number after adding one empties the form
    with st.expander("Add an entry", key="act_add_box", expanded=acts.empty), st.form(f"act_add_{n}", border=False):
        c = st.columns(4)
        day = c[0].date_input("Date", value="today", max_value="today", key=f"act_day_{n}")
        acct = c[1].selectbox("Account", _all_names, index=_all_names.index(picked) if acct_id is not None else None,
                              placeholder="Choose", key=f"act_acct_{n}_{acct_id}")
        kind = c[2].selectbox("Type", list(activity.TYPES), index=None, placeholder="Choose", format_func=activity.TYPES.get, key=f"act_type_{n}")
        amount = c[3].number_input("Amount ($)", min_value=0.0, step=100.0, value=None, key=f"act_amount_{n}")
        c = st.columns(4)
        sym = c[0].text_input("Ticker", key=f"act_sym_{n}", help="For dividends, buys and sells, so Holdings can count them in the ticker's Total return. "
                                                                "Also for coins you move in or out.")
        shares = c[1].number_input("Shares", min_value=0.0, value=None, format="%.12g", key=f"act_shares_{n}", help="For buys and sells, and for coins you move in or out.")
        gain = c[2].number_input("Realized gain ($)", value=None, step=10.0, key=f"act_gain_{n}",
                                 help="For sells: your broker's figure, negative for a loss. Leave it empty if you don't know it.")
        note = c[3].text_input("Note", key=f"act_note_{n}")
        move = st.checkbox("Also change the account's uninvested cash", key=f"act_cash_{n}",
                           help="Adds the amount to the account's cash, or takes it out for a withdrawal, a transfer out or a fee. Not for buys and "
                                "sells. Leave it off if the cash is already right, or your next import will bring it.")
        if st.form_submit_button("Add", type="primary"):
            row = pd.DataFrame([dict(day=day, account_id=ids.get(acct), type=kind, amount=amount, symbol=sym, shares=shares, gain=gain)])
            why = activity.problem(row)
            try:
                if why:
                    raise ValueError(why[0].upper() + why[1:])
                activity.add(day, ids[acct], kind, amount, sym, note, move_cash=move, shares=shares, gain=gain)
            except ValueError as e:
                st.warning(str(e).replace("$", r"\$"))
            else:
                st.session_state["act_add_n"] = n + 1
                st.session_state["saved_toast"] = f"Added the {activity.TYPES[kind].lower()}."
                st.rerun()

    if acts.empty:
        st.info("Nothing recorded yet" + (f" for {md_text(picked)}." if acct_id is not None else "."))
        return
    if kind_pick == "no_gain":
        acts = acts[(acts["type"] == "sell") & acts["gain"].isna()]
        if acts.empty:
            st.caption("Every sell has its realized gain.")
        else:
            st.caption("Type each sell's realized gain, negative for a loss. It leaves this list once it's saved.")
    elif kind_pick == "repeats":
        acts = activity.same_entries(acts)
        if acts.empty:
            st.caption("No entry is the same as another one.")
        else:
            st.caption("These have the same date, account, type, ticker, amount and shares as another entry. Check them with your broker: keep "
                       "them if they really happened twice, or delete the extra one.")
    elif kind_pick == "typed":
        acts = acts[acts["file_key"].isna()]
        st.caption("Entries added in the app, not by a file. One you replaced with the file's version counts as imported." if len(acts) else
                   "Every entry came from a file.")
    elif kind_pick != "All types":
        acts = acts[acts["type"] == kind_pick]
    if year_pick != "All years":
        acts = acts[acts["day"].str.startswith(f"{year_pick}-")]
    if _filter and len(acts):
        _listed = len(acts)
        acts = acts[summary.matches_filter(_filter, acts["symbol"], acts["type"].map(activity.TYPES), acts["account_id"].map(names), acts["note"])]
        if acts.empty:
            st.info("No entries match this filter. Clear it to see them all.")
            return
        st.caption(f"Showing {len(acts)} of {_listed} entries. The totals above don't follow the filter.")
    acts = acts.reset_index(drop=True)  # only what's shown is saved, so entries that are filtered out can't be lost
    flows = acts["type"].isin(list(activity.FLOWS))
    trade_cols = ["shares", "gain"] if kind_pick in (*activity.TRADES, "no_gain") or acts["type"].isin(activity.TRADES).any() else \
        ["shares"] if acts["shares"].notna().any() else []  # coins moved in or out
    flow_cols = ["counts", "status"] if kind_pick in ("All types", "typed", *activity.FLOWS) else []
    shown = pd.DataFrame({
        "id": acts["id"], "day": pd.to_datetime(acts["day"]), "account": acts["account_id"].map(names), "type": acts["type"].map(activity.TYPES),
        "amount": acts["amount"].astype(float), "symbol": acts["symbol"], "note": acts["note"],
        "shares": acts["shares"].astype(float), "gain": acts["gain"].astype(float),
        "counts": pd.to_datetime(acts["counts"].where(flows)),
        "status": [("Waiting" if c is None or pd.isna(c) else "") if f else "" for f, c in zip(flows, acts["counts"])]})
    kinds = {v: k for k, v in activity.TYPES.items()}

    def _entries(e: pd.DataFrame) -> pd.DataFrame:
        """The edited table as activity.save wants it. "Counts from" is only kept when it was changed by hand."""
        e = e[~(e["day"].isna() & e["type"].isna() & e["amount"].isna())]  # empty rows are ignored
        auto = dict(zip(shown["id"], shown["counts"]))
        chosen = dict(zip(acts["id"], acts["counts_day"]))
        counts = []
        for r in e.to_dict("records"):
            was = auto.get(r["id"]) if pd.notna(r["id"]) else None
            same = (pd.isna(r["counts"]) and pd.isna(was)) or (pd.notna(r["counts"]) and pd.notna(was) and pd.Timestamp(r["counts"]) == was)
            counts.append(chosen.get(r["id"]) if same else r["counts"])
        return pd.DataFrame({"id": e["id"], "day": e["day"], "account_id": e["account"].map(ids) if acct_id is None else acct_id,
                             "type": e["type"].map(kinds), "amount": e["amount"], "symbol": e["symbol"], "note": e["note"],
                             "shares": e["shares"], "gain": e["gain"],
                             "counts_day": pd.Series(counts, index=e.index, dtype=object)})

    autosave_editor(
        shown, f"act_edit_{acct_id or 'all'}_{kind_pick}_{year_pick}_{_filter}",
        save=lambda e: activity.save(acts[activity.COLUMNS], _entries(e)),
        check=lambda e: activity.problem(_entries(e)),
        row_id="id",
        num_rows="dynamic", hide_index=True, width="stretch", height=rows_height(len(shown), 20),
        column_order=["day", *(["account"] if acct_id is None else []), "type", "symbol", "amount", *trade_cols, "note", *flow_cols],
        column_config={
            # required: a new row waits until they're filled in. Without it, it counts as empty and goes away at once.
            "day": st.column_config.DateColumn("Date", format="MMM D, YYYY", required=True),
            "account": st.column_config.SelectboxColumn("Account", options=_all_names, required=True),
            "type": st.column_config.SelectboxColumn("Type", options=list(activity.TYPES.values()), required=True),
            "amount": st.column_config.NumberColumn("Amount", format="dollar", required=True),
            "symbol": st.column_config.TextColumn("Ticker"),
            "shares": st.column_config.NumberColumn("Shares", format="%.12g", help="For buys and sells, and for coins you move in or out."),
            "gain": st.column_config.NumberColumn("Realized gain", format="dollar", help="For sells: your broker's figure. Empty when it isn't known."),
            "note": st.column_config.TextColumn("Note"),
            "counts": st.column_config.DateColumn(
                "Counts from", format="MMM D, YYYY",
                help="The day a deposit, withdrawal or transfer counts from in the graph without them: the first day the account was imported "
                     "or edited on or after its date, as the app only sees the money then. Change it if it's wrong; clear it to work it out again."),
            "status": st.column_config.TextColumn("Status", help="Waiting: not counted yet, until the account's next import or edit."),
        },
        disabled=["status"], placeholder="",
    )
    st.caption("Changes save automatically.")


with tab_act:
    if accounts.empty:
        tab_heading("Activity")
        st.info("Add an account in [⚙️ Settings > Accounts](?go=settings-accounts) first.")
    else:
        _activity_tab()

# ---------------- targets & groups ----------------
def _targets_tab() -> None:
    scopes = {COMBINED_LABEL: COMBINED_SCOPE, **{a.name: db.account_scope(a.id) for a in active.itertuples()}}
    scope_label = COMBINED_LABEL if picked_id is None else picked
    tab_heading("Targets", scope_label)
    if not picked_active:
        not_rebalanced_note()
        return
    scope = scopes[scope_label]
    acct_by = dict(zip(active["id"].map(db.account_scope), active["target_by"]))
    all_ticker_accts = len(active) > 0 and (active["target_by"] == "ticker").all()

    if scope == COMBINED_SCOPE:
        target_by = "ticker" if all_ticker_accts else "group"
        help_note("Optional. Used by the Overall table on the Rebalance tab. Leave empty to use the mix of each account's targets. "
                   + ("Every account targets tickers, so these are by ticker." if target_by == "ticker"
                      else "These are by group (accounts that target tickers are rolled up by group there)."), "Optional.")
    else:
        acct_row = active[active["id"] == picked_id].iloc[0]
        target_by = target_by_radio(int(acct_row["id"]), acct_row["target_by"], "targets")

    same_mode = [k for k, sc in scopes.items() if k != scope_label and
                 (acct_by.get(sc) == target_by if sc != COMBINED_SCOPE else
                  ("ticker" if all_ticker_accts else "group") == target_by)]
    copy_from = st.selectbox("Start from another account's targets", ["(no)"] + same_mode, key=f"copy_from_{scope}")  # its own per account

    def _check_targets(e: pd.DataFrame) -> str | None:
        if target_by != "group":
            problem = summary.new_target_problem(e["Ticker"], e["Target %"], syms)
            if problem:
                return problem
        tot = float(e["Target %"].fillna(0).sum())
        if tot > 0 and not adds_up(tot):
            return f"targets add up to {tot:.1f}%. They need to total 100% (or all 0 to clear them)."
        return None

    def _save_targets(e: pd.DataFrame) -> str:
        labels = e["Group"] if target_by == "group" else e["Ticker"].astype(str).str.strip().str.upper()
        tg = dict(zip(labels, e["Target %"].fillna(0)))
        (db.save_targets if target_by == "group" else db.save_ticker_targets)(scope, tg)
        return f"Targets saved for {md_text(scope_label)}."

    pct_col = st.column_config.NumberColumn(min_value=0.0, max_value=100.0, step=0.01, format="%.1f")  # a coarser step would cut 33.33 to 33.3
    # Read-only Current %: today's mix, from the same figures as the Rebalance tab (the Overall table's for all accounts).
    if scope != COMBINED_SCOPE:
        _cur_val = per_acct[picked_id]["cur"]
    elif per_acct:
        _cur_val = pd.concat([v["cur" if target_by == "ticker" else "g_cur"] for v in per_acct.values()]).groupby(level=0).sum()
    else:
        _cur_val = pd.Series(dtype=float)
    _cur_pct = (_cur_val / _cur_val.sum() * 100) if _cur_val.sum() > 0 else _cur_val * 0
    cur_col = st.column_config.NumberColumn("Current %", format="%.1f", help="Today's share of this account's "
                                            "invested value, as on the Rebalance tab: holdings with no group, and small ones it "
                                            "ignores, aren't counted. Read only.")
    if target_by == "group":
        current_t = db.get_targets(scope) if copy_from == "(no)" else db.get_targets(scopes[copy_from])
        t_df = pd.DataFrame({"Group": groups["name"],
                             "Current %": [float(_cur_pct.get(g, 0.0)) for g in groups["name"]],
                             "Target %": [current_t.get(g, 0.0) for g in groups["name"]]})
        t_edit = autosave_editor(t_df, f"t_edit_{scope}_{copy_from}", _save_targets, _check_targets, row_id="Group",
                                 hide_index=True, disabled=["Group", "Current %"], faded="Current %",
                                 column_config={"Current %": cur_col, "Target %": pct_col})
    else:
        current_t = db.get_ticker_targets(scope) if copy_from == "(no)" else db.get_ticker_targets(scopes[copy_from])
        held = holdings[holdings["account_id"].isin(active["id"] if scope == COMBINED_SCOPE else [picked_id])]["symbol"]
        syms = list(dict.fromkeys([*sorted(set(held)), *sorted(current_t)]))
        t_df = pd.DataFrame({"Ticker": syms, "Current %": [float(_cur_pct.get(x, 0.0)) for x in syms],
                             "Target %": [current_t.get(x, 0.0) for x in syms]})
        st.caption("Add a row to target a ticker you don't own yet; buys go straight into it. "
                   "Leave a ticker at 0 to sell out of it in a full rebalance.")
        t_edit = autosave_editor(t_df, f"tt_edit_{scope}_{copy_from}", _save_targets, _check_targets, row_id="Ticker",
                                 hide_index=True, num_rows="dynamic", disabled=["Current %"], faded="Current %",
                                 column_config={"Ticker": st.column_config.TextColumn(required=True),
                                                "Current %": cur_col, "Target %": pct_col})

    total = float(t_edit["Target %"].fillna(0).sum())
    st.caption(f"Total: {total:.1f}%. Changes save automatically once the total is 100%.")
    if copy_from != "(no)":
        if st.button(f"Use {md_text(copy_from)}'s targets for {md_text(scope_label)}", type="primary",
                     disabled=(total > 0 and not adds_up(total))):
            st.toast(_save_targets(t_edit), icon="✅")
            st.session_state.pop(f"copy_from_{scope}", None)
            st.rerun()


with tab_targets:
    _targets_tab()

# ---------------- accounts ----------------
