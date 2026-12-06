"""
rank_items.py

Picks the ~300 most heavily traded items and marks them as tracked.

HOW TO RUN:   python -m tracker.rank_items
HOW OFTEN:    once now, then weekly (batch 4 schedules it), so newly
              popular items (e.g. from a fresh update) get picked up.

HOW ITEMS ARE RANKED
--------------------
1. Pull the last 24 finished hours from /1h (one request per hour,
   each request covers every item).
2. For each item, add up the GP (gold pieces) traded:
       (avg buy price x buy volume) + (avg sell price x sell volume)
   Ranking by GP value instead of item COUNT matters. By count, the
   top of the list would be cheap stuff like feathers and runes traded
   in the millions. By GP, it's the items that actually move the
   economy, while big cheap sellers like runes still make it in.
3. FILTER: an item must have traded in at least 80% of the hours we
   got (20 of 24). This stops a rare item with one huge sale sneaking
   into the top 300 off a single trade.
4. Take the top 300 by GP and mark them tracked.

ONLY EVER ADDS, NEVER REMOVES
-----------------------------
If an item falls out of the top 300 next week, we KEEP tracking it.
Un-tracking it would leave a hole in its price history right when
something interesting (a drop in popularity) might be happening. The
tracked list grows slowly over time, and storage can easily cope.

Items you picked by hand keep tracked_reason = 'manual'.
"""

import math
import time

from tracker import api
from tracker.collect_prices import last_finished_hours
from tracker.db import get_connection
from tracker.run_log import JobRun

TOP_N = 300
HOURS_TO_SAMPLE = 24
MIN_ACTIVE_SHARE = 0.8   # must trade in 80% of sampled hours

# COALESCE(a, b) returns a if it isn't NULL, otherwise b.
# So an item already marked 'manual' stays 'manual', and anything else
# becomes 'top_volume'.
TRACK_SQL = """
UPDATE items
SET is_tracked = 1,
    tracked_reason = COALESCE(tracked_reason, 'top_volume')
WHERE item_id = %s
"""


def format_gp(amount: float) -> str:
    """1234567890 -> '1.23B', the way players write big numbers."""
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if amount >= limit:
            return f"{amount / limit:.2f}{suffix}"
    return f"{amount:.0f}"


def main() -> None:
    with JobRun("rank_items") as run:
        # ---- Step 1: pull 24 hours of data and add up GP per item ----
        gp_traded = {}      # item_id -> total GP over the period
        active_hours = {}   # item_id -> number of hours it traded in
        hours_with_data = 0

        for i, hour in enumerate(last_finished_hours(HOURS_TO_SAMPLE)):
            if i > 0:
                time.sleep(1)  # polite pause between requests
            _, data = api.get_hourly_prices(hour)
            if not data:
                continue  # hour not published yet, just skip it
            hours_with_data += 1

            for item_id_text, entry in data.items():
                item_id = int(item_id_text)
                high_vol = entry.get("highPriceVolume") or 0
                low_vol = entry.get("lowPriceVolume") or 0
                # "or 0" turns a None price (no trades that side) into 0
                gp = ((entry.get("avgHighPrice") or 0) * high_vol
                      + (entry.get("avgLowPrice") or 0) * low_vol)
                gp_traded[item_id] = gp_traded.get(item_id, 0) + gp
                if high_vol + low_vol > 0:
                    active_hours[item_id] = active_hours.get(item_id, 0) + 1

            print(f"  sampled hour {i + 1}/{HOURS_TO_SAMPLE}")

        if hours_with_data == 0:
            raise RuntimeError("Got no hourly data at all, can't rank items.")

        # Work the 80% rule out from the hours we ACTUALLY got, in case
        # the newest hour wasn't published. math.ceil rounds up.
        min_hours = math.ceil(hours_with_data * MIN_ACTIVE_SHARE)

        with get_connection() as conn:
            with conn.cursor() as cur:
                # Only rank items we know about (in our items table),
                # otherwise the foreign keys on price tables would fail.
                cur.execute("SELECT item_id, name, is_tracked FROM items")
                known = {row["item_id"]: row for row in cur.fetchall()}

            # ---- Step 2: filter and rank ----
            eligible = [
                item_id for item_id in gp_traded
                if item_id in known and active_hours.get(item_id, 0) >= min_hours
            ]
            # sorted(..., reverse=True) = biggest GP first
            top = sorted(eligible, key=lambda i: gp_traded[i], reverse=True)[:TOP_N]

            newly_tracked = [i for i in top if not known[i]["is_tracked"]]

            # ---- Step 3: mark them tracked ----
            with conn.cursor() as cur:
                cur.executemany(TRACK_SQL, [(i,) for i in top])
            conn.commit()

            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM items WHERE is_tracked = 1")
                total_tracked = cur.fetchone()["n"]

        # ---- Summary ----
        print(f"\nSampled {hours_with_data} hours. {len(eligible)} items traded "
              f"in at least {min_hours} of them.")
        print(f"Top {len(top)} selected, {len(newly_tracked)} newly tracked. "
              f"{total_tracked} items tracked in total.\n")
        print("Top 15 by GP traded (last 24h):")
        for rank, item_id in enumerate(top[:15], start=1):
            print(f"  {rank:>2}. {known[item_id]['name']:<35} "
                  f"{format_gp(gp_traded[item_id]):>9}")

        run.rows_written = len(newly_tracked)


if __name__ == "__main__":
    main()
