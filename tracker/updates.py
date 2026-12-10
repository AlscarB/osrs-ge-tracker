"""
Updates page: what did each game update do to the market?

  - the biggest reactions to any update across the whole year
  - pick one update to see its top 10 movers, before vs after

The before/after numbers come from v_update_impact: the average daily
mid price for the 2 days BEFORE the update vs the 2 days AFTER it,
skipping the update day itself (it's half before, half after).

The page reads update_top_movers, a table the hourly job refreshes
with the answer from the view v_update_top_movers. Working that view
out takes several seconds, so it's done once an hour instead of on
every visit (see TABLE 12 in sql/schema.sql).
"""

import plotly.graph_objects as go
import streamlit as st

from data_access import prefetch, query
from item_links import item_table
from osrs_style import GREEN, RED, add_sprites, round_gp, sprite_column

st.title("Game update impact")
st.caption("Average price for the 2 days before each update vs the 2 days after. "
           "The update day itself is left out, because updates go live part way through it.")

# ---------------------------------------------------------------------
# Biggest reactions overall
# ---------------------------------------------------------------------
# Start both page-wide queries at once (see data_access.prefetch). The
# single-update table further down depends on which update is picked,
# so that one is asked for later.
q = prefetch(
    top="SELECT update_day, title, item_id, name, icon, mid_before, mid_after, price_change_pct "
        "FROM update_top_movers ORDER BY ABS(price_change_pct) DESC LIMIT 15",
    updates="SELECT update_id, title, DATE(published_at) AS day, url FROM game_updates "
            "WHERE category = 'Game Updates' "
            "  AND published_at >= (SELECT MIN(day) FROM price_daily) + INTERVAL 2 DAY "
            "  AND published_at <= UTC_TIMESTAMP() - INTERVAL 3 DAY "
            "ORDER BY published_at DESC",
)

st.subheader("Biggest reactions this year")
with st.spinner("Loading the biggest reactions..."):
    top = add_sprites(q["top"].result())
if top.empty:
    st.info("No update impacts yet. They appear 2 days after an update.")
    st.stop()

top = round_gp(top, ["mid_before", "mid_after"])
item_table(
    top[["item_id", "update_day", "title", "sprite", "name", "mid_before", "mid_after",
         "price_change_pct"]],
    key="top_reactions",
    column_config={
        "update_day": st.column_config.DateColumn("Date", format="D MMM YYYY"),
        "title": "Update",
        "sprite": sprite_column(),
        "mid_before": st.column_config.NumberColumn("Before (GP)", format="localized"),
        "mid_after": st.column_config.NumberColumn("After (GP)", format="localized"),
        "price_change_pct": st.column_config.NumberColumn("Change", format="%.1f%%"),
    },
    width="stretch",
)

# ---------------------------------------------------------------------
# One update in detail
# ---------------------------------------------------------------------
st.subheader("Look at one update")
with st.spinner("Loading updates..."):
    updates = q["updates"].result()
if updates.empty:
    st.info("No updates with enough price data on both sides yet.")
    st.stop()
labels = [f"{r.day:%d %b %Y} - {r.title}" for r in updates.itertuples()]
choice = st.selectbox("Update", labels)
picked = updates.iloc[labels.index(choice)]

if str(picked["url"]).startswith("http"):
    st.markdown(f"[Read the update post]({picked['url']})")

movers = add_sprites(query(
    "SELECT item_id, name, icon, mid_before, mid_after, price_change_pct, volume_change_pct "
    "FROM update_top_movers WHERE update_id = %s ORDER BY move_rank",
    (int(picked["update_id"]),)))

if movers.empty:
    st.info("No price data around this update.")
else:
    movers = round_gp(movers, ["mid_before", "mid_after"])
    chart_col, table_col = st.columns([2, 3])
    with chart_col:
        ordered = movers.sort_values("price_change_pct")
        fig = go.Figure(go.Bar(
            x=ordered["price_change_pct"], y=ordered["name"], orientation="h",
            marker_color=[GREEN if v > 0 else RED for v in ordered["price_change_pct"]],
            hovertemplate="%{y}: %{x:.1f}%<extra></extra>",
        ))
        fig.update_layout(height=420, title="Price change, %", xaxis_ticksuffix="%")
        st.plotly_chart(fig, width="stretch")
    with table_col:
        item_table(
            movers[["item_id", "sprite", "name", "mid_before", "mid_after",
                    "price_change_pct", "volume_change_pct"]],
            # One key per update, so picking a different update starts
            # with nothing clicked.
            key=f"update_movers_{int(picked['update_id'])}",
            column_config={
                "sprite": sprite_column(),
                "mid_before": st.column_config.NumberColumn("Before", format="localized"),
                "mid_after": st.column_config.NumberColumn("After", format="localized"),
                "price_change_pct": st.column_config.NumberColumn("Price", format="%.1f%%"),
                "volume_change_pct": st.column_config.NumberColumn("Volume", format="%.0f%%"),
            },
            width="stretch", height=420,
        )
