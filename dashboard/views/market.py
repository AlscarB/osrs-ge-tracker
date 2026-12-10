"""
Market page (home): the quick "what's happening right now" view.

  - headline stats: players online, items tracked, flags today,
    when data was last collected
  - top risers and fallers (24 hours or 7 days)
  - the most recent flags

Every number comes from the views in sql/views.sql, so this file is
mostly "ask a view, show the answer".

LOADING
All six queries start at once at the top (prefetch, see
data_access.py). Each section then waits only for its OWN data, so the
headline numbers appear first while the tables are still loading.
"""

import pandas as pd
import streamlit as st

from data_access import prefetch
from item_links import item_table
from osrs_style import add_sprites, round_gp, sprite_column, to_melbourne

st.title("Grand Exchange market")

# ---------------------------------------------------------------------
# Start every query now. They run in the background while the page
# draws, and each section below waits only for the ones it needs.
# ---------------------------------------------------------------------
q = prefetch(
    players="SELECT ts, total_players FROM player_counts "
            "WHERE source = 'world_list' ORDER BY ts DESC LIMIT 25",
    tracked="SELECT COUNT(*) AS n FROM items WHERE is_tracked = 1",
    # Count flags by when the MOVE happened (ts), not when the flag was
    # saved (created_at). The one-off history scan saved a whole year of
    # flags in one go, so counting by created_at showed all 444 as "new".
    # Price flags are dated to the start of their day, so "today and
    # yesterday" (UTC) is used, which always catches the latest daily ones.
    flags_recent="SELECT COUNT(*) AS n FROM flags WHERE ts >= UTC_DATE() - INTERVAL 1 DAY",
    last_run="SELECT MAX(finished_at) AS t FROM collector_runs "
             "WHERE job_name = 'prices_hourly' AND status = 'success'",
    movers="SELECT item_id, name, icon, mid, volume_24h, change_24h_pct, change_7d_pct "
           "FROM v_movers",
    flags="SELECT ts, item_id, name, icon, flag_type, score, update_title "
          "FROM v_flags_detail ORDER BY ts DESC LIMIT 15",
)

# ---------------------------------------------------------------------
# Headline stats
# ---------------------------------------------------------------------
with st.spinner("Loading the latest numbers..."):
    players = q["players"].result()
    tracked = q["tracked"].result()
    flags_recent = q["flags_recent"].result()
    last_run = q["last_run"].result()

c1, c2, c3, c4 = st.columns(4)

if players.empty:
    c1.metric("Players online", "-")
else:
    now_count = int(players.iloc[0]["total_players"])
    # Compare with the reading 24 hours earlier, if we have one.
    day_ago = players[players["ts"] == players.iloc[0]["ts"] - pd.Timedelta(hours=24)]
    delta = None if day_ago.empty else f"{now_count - int(day_ago.iloc[0]['total_players']):+,} vs yesterday"
    c1.metric("Players online", f"{now_count:,}", delta)

c2.metric("Items tracked", int(tracked.iloc[0]["n"]))
c3.metric("Flags, last 2 days", int(flags_recent.iloc[0]["n"]))

if last_run.empty or pd.isna(last_run.iloc[0]["t"]):
    c4.metric("Last collected", "-")
else:
    t = to_melbourne(last_run["t"]).iloc[0]
    # "%I" gives "03", so strip the leading zero by hand. (The "%-I"
    # shortcut that does this works on Linux but crashes on Windows.)
    clock = t.strftime("%I:%M%p").lstrip("0").lower()
    c4.metric("Last collected", f"{t:%a} {clock}")

# ---------------------------------------------------------------------
# Risers and fallers
# ---------------------------------------------------------------------
period = st.radio("Price change over", ["24 hours", "7 days"], horizontal=True)
change_col = "change_24h_pct" if period == "24 hours" else "change_7d_pct"

with st.spinner("Loading price changes..."):
    movers = add_sprites(q["movers"].result())

if movers.empty or movers[change_col].dropna().empty:
    st.info("Not enough history yet for this period. Check back soon.")
else:
    ranked = round_gp(movers.dropna(subset=[change_col]), ["mid"])
    table_config = {
        "sprite": sprite_column(),
        "mid": st.column_config.NumberColumn("Price (GP)", format="localized"),
        change_col: st.column_config.NumberColumn("Change", format="%.1f%%"),
    }
    # item_id is needed for the click-through to the Items page (it's
    # hidden from the table itself, see item_links.py).
    columns = ["item_id", "sprite", "name", "mid", change_col]

    left, right = st.columns(2)
    with left:
        st.subheader("Top risers")
        item_table(ranked.nlargest(10, change_col)[columns], key="risers",
                   column_config=table_config, width="stretch")
    with right:
        st.subheader("Top fallers")
        item_table(ranked.nsmallest(10, change_col)[columns], key="fallers",
                   column_config=table_config, width="stretch")

# ---------------------------------------------------------------------
# Recent flags
# ---------------------------------------------------------------------
st.subheader("Recent flags")
st.caption("Unusual volume spikes and big daily price moves, detected by SQL every hour. "
           "Moves within 2 days of a game update are linked to it.")

with st.spinner("Loading flags..."):
    flags = add_sprites(q["flags"].result())
if flags.empty:
    st.info("No flags yet.")
else:
    flags["update_title"] = flags["update_title"].fillna("-")
    flags["when"] = to_melbourne(flags["ts"]).dt.strftime("%d %b %Y")
    flags["type"] = flags["flag_type"].map({
        "volume_spike": "Volume spike", "price_jump": "Price jump", "price_drop": "Price drop",
    })
    item_table(
        flags[["item_id", "when", "sprite", "name", "type", "score", "update_title"]],
        key="recent_flags",
        column_config={
            "when": "When",
            "sprite": sprite_column(),
            "type": "Type",
            "score": st.column_config.NumberColumn(
                "Score", format="%.1f",
                help="Volume spikes: standard deviations above normal. Price moves: % change."),
            "update_title": "Lines up with update",
        },
        width="stretch",
    )
