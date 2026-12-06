"""
osrs_style.py

Everything about how the dashboard LOOKS, kept in one place:
  - the OSRS colour palette
  - extra CSS (fonts, stone panels, pixel-sharp sprites)
  - a matching Plotly chart theme
  - small helpers for item sprites, GP amounts and Melbourne time

The base colours (background, text, accent) are also set in
.streamlit/config.toml, which Streamlit reads before drawing anything.
This file adds the finishing touches config.toml can't do.

A NOTE ON THE CSS
-----------------
Streamlit doesn't officially support restyling its parts, so we target
elements by their data-testid attributes (like stMetric). Those are
the most stable hooks Streamlit has, but a future Streamlit update
could still rename one. If something stops looking right after an
upgrade, this file is the place to check.
"""

from urllib.parse import quote

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st

# ---------------------------------------------------------------------
# Palette, inspired by the in-game interface
# ---------------------------------------------------------------------
BG = "#2b2219"          # dark stone brown, the page background
PANEL = "#3e3326"       # slightly lighter panel brown
BORDER = "#6b5940"      # panel edges
TEXT = "#e8d9b5"        # parchment text
MUTED = "#c9b88f"       # labels and secondary text
ORANGE = "#ff981f"      # headings, like interface titles
YELLOW = "#ffff00"      # values, like the GE's price text
GREEN = "#00ff00"       # gains
RED = "#ff4040"         # losses

MELBOURNE = "Australia/Melbourne"

# Silkscreen is a free pixel-style font from Google Fonts. It's used
# for headings only. Body text and numbers stay in a normal font,
# because pixel fonts are tiring to read in large amounts.
_CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Silkscreen&display=swap');

h1, h2, h3 {{
    font-family: 'Silkscreen', monospace !important;
    color: {ORANGE} !important;
    font-weight: 400 !important;
    letter-spacing: 0.5px;
}}

/* Metric tiles as stone panels with yellow values */
[data-testid="stMetric"] {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 10px 14px;
}}
[data-testid="stMetricLabel"] {{ color: {MUTED} !important; }}
[data-testid="stMetricValue"] {{ color: {YELLOW} !important; }}

/* Tables and charts sit in the same panel style */
[data-testid="stDataFrame"], [data-testid="stPlotlyChart"] {{
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px;
    background: {PANEL};
}}

/* Streamlit leaves a big gap above the page when the menu is at the
   top. Trim it so the title sits just under the menu. */
[data-testid="stMainBlockContainer"] {{ padding-top: 2.5rem; }}

/* Item sprites are pixel art. "pixelated" keeps them crisp when
   scaled up, instead of the default blur. */
[data-testid="stImage"] img {{ image-rendering: pixelated; }}
</style>
"""


def apply_theme() -> None:
    """Inject the CSS. Called once per page load from app.py."""
    st.markdown(_CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------------
# Plotly theme: every chart in the dashboard uses these colours
# ---------------------------------------------------------------------
pio.templates["osrs"] = go.layout.Template(
    layout=go.Layout(
        paper_bgcolor=PANEL,
        plot_bgcolor=BG,
        font=dict(color=TEXT),
        colorway=[ORANGE, YELLOW, GREEN, RED, MUTED],
        xaxis=dict(gridcolor=BORDER, linecolor=BORDER, zerolinecolor=BORDER),
        yaxis=dict(gridcolor=BORDER, linecolor=BORDER, zerolinecolor=BORDER),
        hoverlabel=dict(bgcolor=PANEL, bordercolor=ORANGE, font=dict(color=TEXT)),
        legend=dict(bgcolor="rgba(0,0,0,0)"),
        margin=dict(l=10, r=10, t=40, b=10),
    )
)
pio.templates.default = "plotly_dark+osrs"


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def icon_url(icon_filename: str | None) -> str | None:
    """
    Item icon filename -> wiki image link. Same logic as
    tracker/api.py's wiki_icon_url(), copied here on purpose: importing
    the tracker package would load its config, which demands the
    collectors' full-access database login. The dashboard shouldn't
    need (or have) that.
    """
    if not icon_filename:
        return None
    return "https://oldschool.runescape.wiki/images/" + quote(icon_filename.replace(" ", "_"))


def add_sprites(df: pd.DataFrame) -> pd.DataFrame:
    """Add a 'sprite' column of image links, built from the 'icon' column."""
    if not df.empty and "icon" in df.columns:
        df = df.copy()
        df["sprite"] = df["icon"].map(icon_url)
    return df


def format_gp(amount) -> str:
    """1234567 -> '1.23M', the way players write big numbers."""
    if amount is None or pd.isna(amount):
        return "-"
    sign = "-" if amount < 0 else ""
    amount = abs(float(amount))
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if amount >= limit:
            return f"{sign}{amount / limit:.2f}{suffix}"
    return f"{sign}{amount:,.0f}"


def round_gp(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """
    Round GP columns to whole coins for display. Averages come out of
    SQL with decimals (1,504,994.63), but GP only exists in whole coins.
    """
    df = df.copy()
    for col in columns:
        if col in df.columns:
            df[col] = df[col].round(0)
    return df


def to_melbourne(series: pd.Series) -> pd.Series:
    """
    Convert UTC times from the database into Melbourne time for display.
    tz_localize says "these times are UTC", tz_convert then shifts them,
    handling daylight saving automatically.
    """
    return pd.to_datetime(series).dt.tz_localize("UTC").dt.tz_convert(MELBOURNE)


def sprite_column(label: str = ""):
    """Table column setting that shows the sprite link as an image."""
    return st.column_config.ImageColumn(label, width="small")
