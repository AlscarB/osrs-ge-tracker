"""
Items page: everything about one item.

  - pick any tracked item
  - its sprite and key facts (buy limit, high alch value)
  - current buy/sell price, margin after GE tax, 24h volume
  - a price chart with volume underneath, game updates marked as
    dotted lines, and flags marked on the price line
  - best time to buy and sell: a weekday x hour heatmap of when the
    price usually sits above or below its daily average (see
    dashboard/timing.py for why it compares each hour with its own day)
  - that item's flag history

  - an optional 14-day price forecast with a likely range, and an
    honest check of whether it beats "the price stays the same"
    (see dashboard/forecast.py for how both work)

Other pages can link straight to an item with ?item=4151 in the
address, which st.query_params reads.

LOADING
As soon as the item is known, its header and flag-history queries all
start at once (prefetch, see data_access.py). Once the time range is
picked, the price, update and flag queries for the chart start
together too. Each section waits only for its own data.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import forecast as fc_model
import timing
from data_access import prefetch, query
from osrs_style import (BG, GREEN, MUTED, ORANGE, RED, YELLOW, format_gp,
                        icon_url, round_gp, to_melbourne)

st.title("Item explorer")

items = query("SELECT item_id, name FROM items WHERE is_tracked = 1 ORDER BY name")
if items.empty:
    st.info("No tracked items yet.")
    st.stop()

# Pre-select the item from the address bar (?item=...) if there is one.
names = items["name"].tolist()
ids = items["item_id"].tolist()
wanted = st.query_params.get("item")
start = ids.index(int(wanted)) if wanted and wanted.isdigit() and int(wanted) in ids else 0

name = st.selectbox("Item", names, index=start)
item_id = int(items.loc[items["name"] == name, "item_id"].iloc[0])
st.query_params["item"] = str(item_id)   # keeps the address shareable

# ---------------------------------------------------------------------
# Header: sprite, facts, current prices
# ---------------------------------------------------------------------
# Start everything that only depends on WHICH item: the header facts,
# current prices, and the flag history at the bottom of the page.
q = prefetch(
    info=("SELECT examine, members, buy_limit, high_alch, icon FROM items WHERE item_id = %s",
          (item_id,)),
    latest=("SELECT * FROM v_item_latest WHERE item_id = %s", (item_id,)),
    history=("SELECT ts, flag_type, score, metric_value, baseline, update_title "
             "FROM v_flags_detail WHERE item_id = %s ORDER BY ts DESC LIMIT 50", (item_id,)),
    # A year of hourly prices for "best time to buy and sell". About
    # 8,760 small rows, cached like everything else.
    pattern=("SELECT ts, mid FROM v_hourly WHERE item_id = %s "
             "AND ts >= UTC_TIMESTAMP() - INTERVAL 365 DAY", (item_id,)),
)
with st.spinner("Loading item..."):
    info = q["info"].result().iloc[0]
    latest = q["latest"].result()

head_icon, head_text = st.columns([1, 12])
url = icon_url(info["icon"])
if url:
    head_icon.image(url, width=56)
head_text.markdown(f"### {name}")
# Build the facts line piece by piece, skipping any fact the item
# doesn't have (some items have no buy limit listed).
facts = ["Members" if info["members"] else "Free-to-play"]
if pd.notna(info["buy_limit"]):
    facts.append(f"Buy limit {int(info['buy_limit']):,} per 4 hours")
if pd.notna(info["high_alch"]):
    facts.append(f"High alch {format_gp(info['high_alch'])}")
head_text.caption(f"{info['examine'] or ''}  \n" + " · ".join(facts))

if not latest.empty:
    row = latest.iloc[0]
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Buy price", format_gp(row["buy_price"]))
    m2.metric("Sell price", format_gp(row["sell_price"]))
    m3.metric("Margin after tax", format_gp(row["margin"]),
              f"{row['roi_pct']:.2f}% ROI" if pd.notna(row["roi_pct"]) else None)
    m4.metric("GE tax per item", format_gp(row["ge_tax"]))
    m5.metric("Traded, 24h", f"{int(row['volume_24h'] or 0):,}")

# ---------------------------------------------------------------------
# Price chart
# ---------------------------------------------------------------------
span_col, fc_col = st.columns([3, 1])
span = span_col.radio("Show", ["7 days (hourly)", "3 months (daily)", "1 year (daily)"],
                      index=2, horizontal=True)
# The forecast works on DAILY prices, so it's only offered on daily views.
show_forecast = (not span.startswith("7 days")) and fc_col.toggle(
    "Show 14-day forecast", help="A statistical forecast from this item's last year of "
                                 "daily prices. Not a promise, see the check below the chart.")


@st.cache_data(ttl=3600, show_spinner="Working out the forecast...")
def item_forecast(item_id: int):
    """
    Forecast and backtest for one item, kept for an hour per item.
    Uses a full year of daily prices whichever view is showing, so the
    forecast is the same whether you're looking at 3 months or 1 year.
    """
    history = query(
        "SELECT day, mid FROM v_daily WHERE item_id = %s "
        "AND day >= UTC_DATE() - INTERVAL 365 DAY ORDER BY day", (item_id,))
    if history.empty:
        return None, None
    series = pd.Series(history["mid"].to_numpy(), index=pd.to_datetime(history["day"]))
    return fc_model.forecast(series), fc_model.backtest(series)


# The chart needs three things for the chosen time range: prices, game
# updates and this item's flags. All three start at once.
#
# The window start is worked out here in Python, so all three queries
# can be sent together. (Before, the update and flag queries waited for
# the prices to come back and used the first price's time instead.)
now_utc = pd.Timestamp.now(tz="UTC").tz_localize(None)
if span.startswith("7 days"):
    # Rounded down to the hour: the start time is part of the query, and
    # the cache only reuses a result for the exact same query. Without
    # rounding, the start would change every second and never be reused.
    window_start = now_utc.floor("h") - pd.Timedelta(days=7)
    price_sql = ("SELECT ts AS t, avg_high, avg_low, mid, volume FROM v_hourly "
                 "WHERE item_id = %s AND ts >= UTC_TIMESTAMP() - INTERVAL 7 DAY ORDER BY ts",
                 (item_id,))
else:
    days = 90 if span.startswith("3 months") else 365
    window_start = now_utc.normalize() - pd.Timedelta(days=days)
    price_sql = ("SELECT day AS t, avg_high, avg_low, mid, volume FROM v_daily "
                 "WHERE item_id = %s AND day >= UTC_DATE() - INTERVAL %s DAY ORDER BY day",
                 (item_id, days))
start_param = window_start.to_pydatetime()
chart_q = prefetch(
    prices=price_sql,
    updates=("SELECT title, published_at FROM game_updates "
             "WHERE category = 'Game Updates' AND published_at >= %s ORDER BY published_at",
             (start_param,)),
    item_flags=("SELECT ts, flag_type, score FROM flags WHERE item_id = %s AND ts >= %s",
                (item_id, start_param)),
)

# The forecast (if switched on) is worked out here, AFTER the chart
# queries above have been sent, so the two overlap instead of queueing.
future, scores = item_forecast(item_id) if show_forecast else (None, None)

with st.spinner("Loading price history..."):
    prices = chart_q["prices"].result()
if not prices.empty:
    prices["t"] = (to_melbourne(prices["t"]) if span.startswith("7 days")
                   else pd.to_datetime(prices["t"]).dt.tz_localize(None))

if prices.empty:
    st.info("No price history for this period yet.")
else:
    start_time = prices["t"].min()
    # Make the start time comparable with UTC database times.
    start_utc = (start_time.tz_convert("UTC").tz_localize(None)
                 if getattr(start_time, "tzinfo", None) else start_time)

    updates = chart_q["updates"].result()
    item_flags = chart_q["item_flags"].result()
    # An item with less history than the window (e.g. a new item) starts
    # later than window_start. Keep only updates from its first price
    # onwards, as before, so the chart doesn't stretch into empty space.
    if not updates.empty:
        updates = updates[pd.to_datetime(updates["published_at"]) >= start_utc]
    if not item_flags.empty:
        item_flags = item_flags[pd.to_datetime(item_flags["ts"]) >= start_utc]

    # Two stacked charts sharing one time axis: price on top (bigger),
    # volume underneath.
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True,
                        row_heights=[0.72, 0.28], vertical_spacing=0.04)

    fig.add_trace(go.Scatter(x=prices["t"], y=prices["avg_high"], name="Sell (high)",
                             line=dict(color=GREEN, width=1), opacity=0.6), row=1, col=1)
    fig.add_trace(go.Scatter(x=prices["t"], y=prices["avg_low"], name="Buy (low)",
                             line=dict(color=RED, width=1), opacity=0.6), row=1, col=1)
    fig.add_trace(go.Scatter(x=prices["t"], y=prices["mid"], name="Mid price",
                             line=dict(color=YELLOW, width=2)), row=1, col=1)
    fig.add_trace(go.Bar(x=prices["t"], y=prices["volume"], name="Volume",
                         marker_color=ORANGE, opacity=0.7), row=2, col=1)

    # Game updates: a dotted line each, plus a hoverable marker at the
    # top so you can read the update's title.
    if not updates.empty:
        upd_times = (to_melbourne(updates["published_at"]) if span.startswith("7 days")
                     else pd.to_datetime(updates["published_at"]).dt.normalize())
        for t in upd_times:
            fig.add_vline(x=t, line=dict(color=MUTED, dash="dot", width=1))
        fig.add_trace(go.Scatter(
            x=upd_times, y=[prices["mid"].max() * 1.04] * len(updates), mode="markers",
            marker=dict(symbol="triangle-down", size=10, color=MUTED),
            name="Game update", text=updates["title"], hovertemplate="%{text}<extra></extra>",
        ), row=1, col=1)

    # Flags: markers sitting on the mid price line on the flagged day.
    if not item_flags.empty:
        flag_times = (to_melbourne(item_flags["ts"]) if span.startswith("7 days")
                      else pd.to_datetime(item_flags["ts"]).dt.normalize())
        lookup = prices.set_index("t")["mid"]
        flag_y = [lookup.asof(t) if t >= lookup.index.min() else None for t in flag_times]
        labels = item_flags["flag_type"].str.replace("_", " ").str.capitalize() + \
            " (score " + item_flags["score"].round(1).astype(str) + ")"
        fig.add_trace(go.Scatter(
            x=flag_times, y=flag_y, mode="markers", name="Flag",
            marker=dict(symbol="star", size=12, color=ORANGE, line=dict(color=YELLOW, width=1)),
            text=labels, hovertemplate="%{text}<extra></extra>",
        ), row=1, col=1)

    # Forecast: the likely range as a shaded band, and the forecast as a
    # dashed line. Plotly fills a band by drawing the upper edge first
    # (invisible), then the lower edge with fill="tonexty", meaning
    # "colour in up to the previous line".
    if future is not None:
        fig.add_trace(go.Scatter(
            x=future.index, y=future["upper"], mode="lines", line=dict(width=0),
            showlegend=False, hoverinfo="skip"), row=1, col=1)
        fig.add_trace(go.Scatter(
            x=future.index, y=future["lower"], mode="lines", line=dict(width=0),
            fill="tonexty", fillcolor="rgba(255,152,31,0.18)", name="Likely range (80%)",
            hoverinfo="skip"), row=1, col=1)
        # Start the dashed line at the last real price so it joins up.
        line_x = [prices["t"].iloc[-1]] + list(future.index)
        line_y = [prices["mid"].iloc[-1]] + list(future["forecast"])
        fig.add_trace(go.Scatter(
            x=line_x, y=line_y, mode="lines", name="Forecast",
            line=dict(color=ORANGE, width=2, dash="dash"),
            hovertemplate="Forecast %{x|%d %b}: %{y:,.0f} GP<extra></extra>"), row=1, col=1)

    fig.update_layout(height=520, hovermode="x unified",
                      legend=dict(orientation="h", y=1.08))
    if future is not None:
        # Two weeks of forecast is a sliver next to a year of history, so
        # zoom to the last 3 months plus the forecast. Double-clicking
        # the chart still zooms back out to everything.
        fig.update_xaxes(range=[future.index[0] - pd.Timedelta(days=90),
                                future.index[-1] + pd.Timedelta(days=2)])
    fig.update_yaxes(title_text="GP", row=1, col=1)
    fig.update_yaxes(title_text="Traded", row=2, col=1)
    st.plotly_chart(fig, width="stretch")

    if show_forecast:
        if future is None:
            st.caption("Not enough daily history to forecast this item yet (needs about 2 months).")
        else:
            last_mid = prices["mid"].iloc[-1]
            end = future.iloc[-1]
            f1, f2, f3 = st.columns(3)
            f1.metric("Forecast in 14 days", format_gp(end["forecast"]),
                      f"{(end['forecast'] / last_mid - 1) * 100:+.1f}% from now")
            f2.metric("Likely range (80%)",
                      f"{format_gp(end['lower'])} to {format_gp(end['upper'])}")
            if not scores:
                st.caption("Not enough history yet to test how accurate this forecast is "
                           "(the check needs about 3 months of daily prices).")
            else:
                # Positive = the forecast beat the flat guess by that many
                # percentage points. Tiny gaps read as "same" rather than
                # a confusing "-0.0".
                gap = scores["naive_error"] - scores["model_error"]
                same = abs(gap) < 0.05
                gap_text = "same as flat guess" if same else f"{gap:+.1f} pts vs flat guess"
                f3.metric("Forecast error (backtest)", f"{scores['model_error']:.1f}%", gap_text,
                          # No green/red arrow when there's no real difference.
                          delta_color="off" if same else "normal",
                          help="Average % the forecast was off over 14 days, tested from 4 "
                               "recent starting points. Compared with simply assuming the "
                               "price stays the same.")
                st.caption(fc_model.verdict(scores))

# ---------------------------------------------------------------------
# Best time to buy and sell
# ---------------------------------------------------------------------
st.subheader("Best time to buy and sell")
with st.spinner("Looking for a daily pattern..."):
    grid = timing.hourly_pattern(q["pattern"].result())

if grid is None:
    st.caption(f"Needs at least {timing.MIN_DAYS} days of hourly prices to find a pattern.")
else:
    text, matters = timing.summary(grid)
    st.markdown(text)
    st.caption("Each square is how far that hour's price usually sits above or below the rest "
               "of the same day, averaged over the last year. Comparing within each day means "
               "the item's long-term rise or fall doesn't skew it. Melbourne time. Green = "
               "cheaper (better to buy), red = dearer (better to sell).")

    # Colour scale centred on 0, and the same distance either side, so
    # +1% and -1% are equally strong colours.
    limit = max(abs(grid.min().min()), abs(grid.max().max()), 0.1)
    heat = go.Figure(go.Heatmap(
        z=grid.values,
        x=[timing.hour_label(h) for h in grid.columns],
        y=list(grid.index),
        zmid=0, zmin=-limit, zmax=limit,
        colorscale=[[0, GREEN], [0.5, BG], [1, RED]],
        hovertemplate="%{y} %{x}: %{z:+.2f}% vs that day's average<extra></extra>",
        colorbar=dict(title="vs day avg", ticksuffix="%"),
    ))
    heat.update_layout(height=300)
    heat.update_yaxes(autorange="reversed")   # Monday at the top
    st.plotly_chart(heat, width="stretch")

# ---------------------------------------------------------------------
# Flag history
# ---------------------------------------------------------------------
st.subheader("Flags for this item")
history = q["history"].result()
if history.empty:
    st.caption("Nothing unusual detected for this item yet.")
else:
    history["update_title"] = history["update_title"].fillna("-")
    history = round_gp(history, ["metric_value", "baseline"])
    history["when"] = to_melbourne(history["ts"]).dt.strftime("%d %b %Y %H:%M")
    st.dataframe(
        history[["when", "flag_type", "score", "metric_value", "baseline", "update_title"]],
        column_config={
            "when": "When", "flag_type": "Type",
            "score": st.column_config.NumberColumn("Score", format="%.1f"),
            "metric_value": st.column_config.NumberColumn("Seen", format="localized"),
            "baseline": st.column_config.NumberColumn("Normal", format="localized"),
            "update_title": "Lines up with update",
        },
        hide_index=True, width="stretch",
    )
