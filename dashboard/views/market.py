"""
Market page (home): the quick "what's happening right now" view.

  - headline stats: players online, items tracked, flags today,
    when data was last collected
  - the GE index: the whole market as one line, for the last year
    (v_ge_index) or back to 2015 (ge_index_history), with game updates
    marked and the daily player count on a second scale
  - top risers and fallers (24 hours or 7 days)
  - the most recent flags

Every number comes from the views in sql/views.sql, so this file is
mostly "ask a view, show the answer".

LOADING
All ten queries start at once at the top (prefetch, see
data_access.py). Each section then waits only for its OWN data, so the
headline numbers appear first while the tables are still loading.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data_access import prefetch
from item_links import item_table
from osrs_style import MUTED, ORANGE, YELLOW, add_sprites, round_gp, sprite_column, to_melbourne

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
    # The GE index chart: the index, game updates to mark on it, and the
    # average players online each day (UTC days, to match the index).
    ge_index="SELECT day, index_value, change_pct, items_counted FROM v_ge_index ORDER BY day",
    ge_index_history="SELECT day, index_value, change_pct, items_counted "
                     "FROM ge_index_history ORDER BY day",
    index_updates="SELECT DATE(published_at) AS day, title FROM game_updates "
                  "WHERE category = 'Game Updates' ORDER BY published_at",
    # Only days with at least 20 hourly readings. Player numbers swing
    # from about 60k to 120k through the day, so a day with only 2 or 3
    # readings (before the hourly timer was fixed) averages whichever
    # hours it happened to catch, and made the line jump around.
    players_daily="SELECT DATE(ts) AS day, AVG(total_players) AS avg_players "
                  "FROM player_counts WHERE source = 'world_list' "
                  "GROUP BY DATE(ts) HAVING COUNT(*) >= 20 ORDER BY day",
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
# GE index
# ---------------------------------------------------------------------
# Two versions of the same index, picked with a toggle:
#   Last year:   from our own real-time prices (v_ge_index, live view)
#   Since 2015:  from Jagex's daily guide prices (ge_index_history, a
#                table the weekly job saves, because the view behind it
#                works through ~1.2 million rows)
# Both use exactly the same method. See the comments on v_ge_index in
# sql/views.sql.
st.subheader("GE index")
span = st.radio("Show", ["Last year (live prices)", "Since 2015 (GE guide prices)"],
                horizontal=True, label_visibility="collapsed", key="index_span")
long_run = span.startswith("Since 2015")

with st.spinner("Loading the GE index..."):
    ge_index = q["ge_index_history" if long_run else "ge_index"].result()
    index_updates = q["index_updates"].result()
    players_daily = q["players_daily"].result()

if ge_index.empty:
    st.info("The long-run index hasn't been built yet. It appears after the weekly history "
            "job runs." if long_run else "Not enough daily price history yet for the index.")
else:
    ge_index["day"] = pd.to_datetime(ge_index["day"])
    latest = ge_index.iloc[-1]

    def change_since(days: int) -> str:
        """Percentage change in the index over the last `days` days."""
        past = ge_index[ge_index["day"] <= latest["day"] - pd.Timedelta(days=days)]
        if past.empty:
            return "-"
        return f"{(latest['index_value'] / past.iloc[-1]['index_value'] - 1) * 100:+.1f}%"

    method = ("Each day, every tracked item's price change counts in proportion to how much "
              "GP is normally traded in it (its 30-day average), so busy markets matter most. "
              "Items in their first 14 days are left out while they find their price. ")
    if long_run:
        st.caption(
            f"The whole market as one number, back to {ge_index['day'].min():%b %Y} "
            f"(100 = the start). Built from Jagex's daily GE guide prices, which are smoothed "
            f"and lag the real market, so treat the early years as a rough shape. " + method +
            f"Jagex's trading volumes only start in late 2018, so before then each item's "
            f"weight is an estimate (its first month of real volume). It only follows today's "
            f"tracked items, so items that were big years ago but have since faded aren't in "
            f"it. Latest: **{latest['index_value']:.1f}** on {latest['day']:%d %b %Y} "
            f"(1 year {change_since(365)}, 5 years {change_since(5 * 365)})."
        )
    else:
        st.caption(
            f"The whole market as one number, like a share market index. 100 = where the "
            f"market started a year ago. " + method +
            f"Latest: **{latest['index_value']:.1f}** on {latest['day']:%d %b} "
            f"(1 day {change_since(1)}, 30 days {change_since(30)}, "
            f"since the start {latest['index_value'] - 100:+.1f}%)."
        )

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=ge_index["day"], y=ge_index["index_value"], name="GE index",
        mode="lines", line=dict(color=YELLOW, width=2 if not long_run else 1.5),
        customdata=ge_index[["change_pct", "items_counted"]],
        hovertemplate="%{x|%d %b %Y}: %{y:.1f} (%{customdata[0]:+.2f}% that day, "
                      "%{customdata[1]} items)<extra></extra>",
    ))

    # Game updates as dots ON the index line, so you can see what the
    # market did around each one. merge_asof finds the index value on
    # (or just before) each update's day.
    if not index_updates.empty:
        ups = index_updates.assign(day=pd.to_datetime(index_updates["day"])).sort_values("day")
        ups = ups[ups["day"].between(ge_index["day"].min(), ge_index["day"].max())]
        if not ups.empty:
            ups = pd.merge_asof(ups, ge_index[["day", "index_value"]], on="day")
            fig.add_trace(go.Scatter(
                x=ups["day"], y=ups["index_value"], name="Game update", mode="markers",
                # Smaller dots over 10+ years, or they'd bury the line.
                marker=dict(color=ORANGE, size=5 if long_run else 8, symbol="diamond"),
                text=ups["title"], hovertemplate="%{x|%d %b %Y}: %{text}<extra></extra>",
            ))

    # Players online on a SECOND scale (right-hand axis), because it's in
    # the hundred-thousands while the index sits around 100. Player
    # counts only started in Dec 2026, so they're left off the long view,
    # where they'd be a squiggle at the very end.
    show_players = not long_run and not players_daily.empty
    if show_players:
        fig.add_trace(go.Scatter(
            x=pd.to_datetime(players_daily["day"]), y=players_daily["avg_players"],
            name="Avg players online", yaxis="y2", mode="lines",
            line=dict(color=MUTED, width=1.5, dash="dot"),
            hovertemplate="%{x|%d %b}: %{y:,.0f} players on average<extra></extra>",
        ))

    zoom = ([dict(count=1, label="1Y", step="year", stepmode="backward"),
             dict(count=3, label="3Y", step="year", stepmode="backward"),
             dict(count=5, label="5Y", step="year", stepmode="backward"),
             dict(step="all", label="All")] if long_run else
            [dict(count=1, label="1M", step="month", stepmode="backward"),
             dict(count=3, label="3M", step="month", stepmode="backward"),
             dict(count=6, label="6M", step="month", stepmode="backward"),
             dict(step="all", label="1Y")])
    fig.update_layout(
        height=380, hovermode="closest",
        yaxis=dict(title="Index (100 = the start)"),
        # Legend top-right, so it doesn't sit under the zoom buttons.
        legend=dict(orientation="h", y=1.08, x=1, xanchor="right"),
        # Quick zoom buttons above the chart.
        xaxis=dict(rangeselector=dict(buttons=zoom)),
    )
    if show_players:
        fig.update_layout(yaxis2=dict(title="Players online", overlaying="y", side="right",
                                      showgrid=False, tickformat=",.0f"))
    st.plotly_chart(fig, width="stretch")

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
