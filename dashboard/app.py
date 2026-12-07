"""
app.py : the dashboard's front door

HOW TO RUN (from the project's top folder, with the venv active):

    streamlit run dashboard/app.py

Streamlit re-runs this whole file from the top every time someone
clicks something. Each run, this file:
  1. sets the browser tab title and wide layout
  2. applies the OSRS styling
  3. builds the navigation bar
  4. runs whichever page is selected

PAGES
-----
Each page is its own file in dashboard/views/. st.navigation builds the
menu from the list below, and position="top" puts it across the top of
the screen like the mockup, instead of in a sidebar.
The icons are Google's Material Symbols, which Streamlit has built in.
"""

import streamlit as st

from osrs_style import apply_theme

st.set_page_config(page_title="OSRS GE tracker", page_icon=":material/storefront:",
                   layout="wide")
apply_theme()

pages = [
    st.Page("views/market.py",   title="Market",   icon=":material/storefront:", default=True),
    st.Page("views/items.py",    title="Items",    icon=":material/search:"),
    st.Page("views/updates.py",  title="Updates",  icon=":material/campaign:"),
    st.Page("views/flipping.py", title="Flipping", icon=":material/currency_exchange:"),
    st.Page("views/players.py",  title="Players",  icon=":material/groups:"),
    st.Page("views/training.py", title="Training", icon=":material/fitness_center:"),
    st.Page("views/pipeline.py", title="Pipeline", icon=":material/monitor_heart:"),
]

st.navigation(pages, position="top").run()

# Footer on every page: data credits and the not-affiliated notice.
st.caption(
    "Prices from the [OSRS Wiki Real-time Prices API](https://oldschool.runescape.wiki/w/RuneScape:Real-time_Prices) "
    "(CC BY-NC-SA 3.0). Player counts and news from runescape.com. Item images from the OSRS Wiki. "
    "Player training stats from [Wise Old Man](https://wiseoldman.net). "
    "Old School RuneScape is a trademark of Jagex Ltd. This project is not affiliated with Jagex. "
    "Times shown in Melbourne time."
)
