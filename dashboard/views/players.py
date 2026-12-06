"""
Players page: how many people are playing, and when.

  - player count over time (hourly snapshots)
  - a "busiest times" heatmap: average players by day of week and
    hour, in Melbourne time

The heatmap fills in as data builds up. It needs a week of snapshots
before every square has a value.
"""

import plotly.graph_objects as go
import streamlit as st

from data_access import query
from osrs_style import BG, ORANGE, PANEL, YELLOW, to_melbourne

st.title("Players online")

counts = query(
    "SELECT ts, total_players FROM player_counts "
    "WHERE source = 'world_list' AND ts >= UTC_TIMESTAMP() - INTERVAL 90 DAY ORDER BY ts"
)
if counts.empty:
    st.info("No player counts collected yet.")
    st.stop()

counts["t"] = to_melbourne(counts["ts"])

m1, m2, m3 = st.columns(3)
m1.metric("Online now", f"{int(counts['total_players'].iloc[-1]):,}")
m2.metric("Peak (last 90 days)", f"{int(counts['total_players'].max()):,}")
m3.metric("Average", f"{int(counts['total_players'].mean()):,}")

# ---------------------------------------------------------------------
# Trend line
# ---------------------------------------------------------------------
fig = go.Figure(go.Scatter(x=counts["t"], y=counts["total_players"], mode="lines",
                           line=dict(color=YELLOW, width=2), name="Players",
                           hovertemplate="%{x|%a %d %b %I:%M%p}: %{y:,}<extra></extra>"))
fig.update_layout(height=360, title="Players online over time")
st.plotly_chart(fig, width="stretch")

# ---------------------------------------------------------------------
# Busiest times heatmap
# ---------------------------------------------------------------------
st.subheader("Busiest times")
days_collected = (counts["ts"].max() - counts["ts"].min()).days
if days_collected < 7:
    st.caption(f"Building up: {days_collected} day(s) collected so far. "
               "Gaps fill in once there's a full week of data.")

counts["weekday"] = counts["t"].dt.dayofweek   # 0 = Monday
counts["hour"] = counts["t"].dt.hour
# pivot_table: rows = day of week, columns = hour, values = average
grid = counts.pivot_table(index="weekday", columns="hour", values="total_players",
                          aggfunc="mean").reindex(index=range(7), columns=range(24))

day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
hour_labels = [f"{(h % 12) or 12}{'am' if h < 12 else 'pm'}" for h in range(24)]
heat = go.Figure(go.Heatmap(
    z=grid.values, x=hour_labels, y=day_names,
    colorscale=[[0, BG], [0.5, ORANGE], [1, YELLOW]],
    hovertemplate="%{y} %{x}: %{z:,.0f} players<extra></extra>",
    colorbar=dict(title="Players"),
))
heat.update_layout(height=320, title="Average players by day and hour (Melbourne time)",
                   plot_bgcolor=PANEL)
heat.update_yaxes(autorange="reversed")   # Monday at the top
st.plotly_chart(heat, width="stretch")
