"""
timing.py

"Best time to buy and sell": does an item's price follow a pattern
through the day and the week? Used by the Items page.

THE TRAP THIS AVOIDS
--------------------
The obvious method is "average price at 3am vs average price at 8pm"
over a whole year. But if the item went UP over the year, every hour's
average is mostly telling you about the trend, and tiny differences in
which days happen to have data can swamp the real daily pattern.

So instead, each hourly price is compared with THAT SAME DAY's average
price for the item:

    +1.2% = this hour was 1.2% dearer than the rest of its own day

Those percentages don't care whether the item drifted up or down over
the year, so averaging them by weekday and hour shows the pattern on
its own.

All of this uses MELBOURNE time (a "day" runs midnight to midnight in
Melbourne), because that's when you'd actually be logging in. The
conversion happens here in Python, not in SQL, because daylight saving
shifts Melbourne's offset from UTC twice a year.

WHEN THE PATTERN DOESN'T MATTER
-------------------------------
If the gap between the cheapest and dearest time is smaller than the 2%
GE tax, then buying at the cheap time and selling at the dear time
loses money after tax, so the page says timing doesn't really matter.
"""

import pandas as pd

MELBOURNE = "Australia/Melbourne"
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

GE_TAX_PCT = 2.0     # the GE tax, as a %, for the "does timing matter" test
MIN_DAYS = 28        # fewer days of history than this = not enough to trust
MIN_PER_CELL = 3     # each weekday/hour square needs at least this many readings


def hourly_pattern(prices: pd.DataFrame) -> pd.DataFrame | None:
    """
    prices: one row per hour, with columns
        ts   the hour, in UTC (as stored in the database)
        mid  the average price that hour

    Returns a 7 x 24 table (rows Mon..Sun, columns hour 0..23, in
    Melbourne time). Each cell is the average % that hour sat above
    (+) or below (-) its own day's average price. Cells with too few
    readings are left empty (NaN).

    Returns None if there isn't enough history to say anything.
    """
    df = prices.dropna(subset=["mid"]).copy()
    df = df[df["mid"] > 0]
    if df.empty:
        return None

    # UTC -> Melbourne. tz_localize says "these times are UTC", then
    # tz_convert shifts them to Melbourne, daylight saving included.
    local = pd.to_datetime(df["ts"]).dt.tz_localize("UTC").dt.tz_convert(MELBOURNE)
    df["date"] = local.dt.date
    df["weekday"] = local.dt.weekday   # 0 = Monday
    df["hour"] = local.dt.hour

    if df["date"].nunique() < MIN_DAYS:
        return None

    # Each hour vs its own day's average. transform("mean") puts each
    # day's average on every row of that day, so the division lines up.
    day_avg = df.groupby("date")["mid"].transform("mean")
    df["vs_day_pct"] = (df["mid"] / day_avg - 1) * 100

    cells = df.groupby(["weekday", "hour"])["vs_day_pct"].agg(["mean", "count"])
    cells.loc[cells["count"] < MIN_PER_CELL, "mean"] = float("nan")

    # Reshape into the 7 x 24 grid, filling in any missing hours as empty.
    grid = cells["mean"].unstack("hour").reindex(index=range(7), columns=range(24))
    grid.index = DAY_NAMES
    return grid


def hour_label(hour: int) -> str:
    """0 -> '12am', 13 -> '1pm'."""
    return f"{hour % 12 or 12}{'am' if hour < 12 else 'pm'}"


def summary(grid: pd.DataFrame) -> tuple[str, bool]:
    """
    A one-line plain-English summary of the grid, and whether the
    pattern is big enough to matter (bigger than the GE tax).
    """
    stacked = grid.stack()   # one value per (day, hour), empties dropped
    if stacked.empty:
        return "Not enough readings yet to find a pattern.", False

    cheap_day, cheap_hour = stacked.idxmin()
    dear_day, dear_hour = stacked.idxmax()
    gap = stacked.max() - stacked.min()

    text = (f"Usually cheapest **{cheap_day} around {hour_label(cheap_hour)}** "
            f"({stacked.min():+.1f}% vs that day's average) and dearest "
            f"**{dear_day} around {hour_label(dear_hour)}** ({stacked.max():+.1f}%), "
            f"about **{gap:.1f}%** apart.")
    matters = gap >= GE_TAX_PCT
    if not matters:
        text += (f" That's less than the {GE_TAX_PCT:.0f}% GE tax, so buying at the cheap "
                 f"time and selling at the dear time wouldn't pay. For this item, timing "
                 f"doesn't really matter.")
    return text, matters
