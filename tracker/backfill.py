"""
backfill.py

Fills in history for tracked items, so the project has data from day
one instead of waiting months for the hourly collector to build it up.

HOW TO RUN:   python -m tracker.backfill
HOW OFTEN:    once now. Run it again any time new items get tracked
              (rank_items adds some), and it only does the new ones.
TAKES:        about 10 minutes for 300 items (2 requests per item,
              with a 1 second pause after each)

WHAT IT SAVES, PER ITEM
-----------------------
  lookback=1y -> price_daily  (one row per day, source = 'backfill')
  lookback=7d -> price_hourly (one row per hour)

RESUMABLE
---------
Each item is saved and committed on its own. Before starting, we ask
the database which items already have backfilled daily rows and skip
them. So if it crashes, your internet drops, or you press Ctrl+C, just
run it again and it carries on where it stopped.

Daily and hourly data for an item are committed TOGETHER, so "has
daily backfill rows" reliably means "this item is fully done".

UNFINISHED PERIODS ARE SKIPPED
------------------------------
The newest day (and newest hour) in the API reply is usually still in
progress, so its volume is only partial. Saving it would make today
look like a quiet day. We drop any point whose period hasn't ended.

GAPS IN THE HOURLY DATA
-----------------------
The 7-day history leaves out hours where nobody traded. We fill those
gaps with zero-volume rows, the same rule collect_prices.py uses, so
quiet hours look the same whichever script saved them. Gap rows use
INSERT IGNORE, which means "skip this row if one already exists", so a
gap row can never overwrite real data the hourly collector saved.
"""

import time
from datetime import timezone, datetime

from tracker import api
from tracker.collect_prices import to_utc_datetime
from tracker.db import get_connection
from tracker.run_log import JobRun

PAUSE_SECONDS = 1
DAY = 86400
HOUR = 3600

# SPEED NOTE (learned the hard way):
# PyMySQL's executemany() only sends rows in one big batch when EVERY
# value in the VALUES (...) part is a %s placeholder. Type even one
# fixed value in, like 'backfill' or NULL, and it silently falls back
# to sending rows ONE AT A TIME. With the database in Singapore, that
# turned a 10 minute job into hours. So every value below is passed
# in as a placeholder, including the fixed ones.

DAILY_UPSERT_SQL = """
INSERT INTO price_daily
    (item_id, day, avg_high, avg_low, high_vol, low_vol, source)
VALUES
    (%s, %s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    avg_high = VALUES(avg_high),
    avg_low  = VALUES(avg_low),
    high_vol = VALUES(high_vol),
    low_vol  = VALUES(low_vol)
"""

HOURLY_UPSERT_SQL = """
INSERT INTO price_hourly
    (item_id, ts, avg_high, avg_low, high_vol, low_vol)
VALUES
    (%s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    avg_high = VALUES(avg_high),
    avg_low  = VALUES(avg_low),
    high_vol = VALUES(high_vol),
    low_vol  = VALUES(low_vol)
"""

HOURLY_GAP_SQL = """
INSERT IGNORE INTO price_hourly
    (item_id, ts, avg_high, avg_low, high_vol, low_vol)
VALUES
    (%s, %s, %s, %s, %s, %s)
"""


def finished_points(points: list[dict], period_seconds: int) -> list[dict]:
    """Keep only points whose whole period has already ended."""
    now = time.time()
    return [p for p in points if p["timestamp"] + period_seconds <= now]


def daily_rows(item_id: int, points: list[dict]) -> list[tuple]:
    rows = []
    for p in finished_points(points, DAY):
        # Turn the Unix timestamp into a calendar date (in UTC).
        day = datetime.fromtimestamp(p["timestamp"], tz=timezone.utc).date()
        rows.append((
            item_id, day,
            p.get("avgHighPrice"), p.get("avgLowPrice"),
            p.get("highPriceVolume") or 0, p.get("lowPriceVolume") or 0,
            "backfill",   # the price_daily.source value
        ))
    return rows


def hourly_rows(item_id: int, points: list[dict]) -> tuple[list[tuple], list[tuple]]:
    """
    Returns (real_rows, gap_rows).
    gap_rows = hours between the first and last point that the API
    left out because nothing traded.
    """
    points = finished_points(points, HOUR)
    real, gaps = [], []
    if not points:
        return real, gaps

    seen = set()
    for p in points:
        seen.add(p["timestamp"])
        real.append((
            item_id, to_utc_datetime(p["timestamp"]),
            p.get("avgHighPrice"), p.get("avgLowPrice"),
            p.get("highPriceVolume") or 0, p.get("lowPriceVolume") or 0,
        ))

    # Walk hour by hour from the first point to the last and note any
    # hour that's missing.
    first, last = points[0]["timestamp"], points[-1]["timestamp"]
    for ts in range(first, last, HOUR):
        if ts not in seen:
            # No prices (None -> NULL) and zero volume.
            gaps.append((item_id, to_utc_datetime(ts), None, None, 0, 0))
    return real, gaps


def main() -> None:
    with JobRun("backfill") as run:
        with get_connection() as conn:
            with conn.cursor() as cur:
                # Tracked items that DON'T yet have backfilled daily rows.
                # LEFT JOIN keeps every tracked item, and the matching
                # price_daily columns are NULL when there's no backfill,
                # which is what "d.item_id IS NULL" picks out.
                cur.execute(
                    """
                    SELECT i.item_id, i.name
                    FROM items i
                    LEFT JOIN (
                        SELECT DISTINCT item_id FROM price_daily
                        WHERE source = 'backfill'
                    ) d ON d.item_id = i.item_id
                    WHERE i.is_tracked = 1 AND d.item_id IS NULL
                    ORDER BY i.item_id
                    """
                )
                todo = cur.fetchall()

            if not todo:
                print("Nothing to do, every tracked item is already backfilled.")
                return

            minutes = len(todo) * 2 * PAUSE_SECONDS / 60
            print(f"Backfilling {len(todo)} items (roughly {minutes:.0f}+ minutes).\n")

            total_rows = 0
            failed = []   # items that errored, reported at the end

            for n, item in enumerate(todo, start=1):
                item_id, name = item["item_id"], item["name"]
                try:
                    daily_points = api.get_timeseries(item_id, "1y")
                    time.sleep(PAUSE_SECONDS)
                    hourly_points = api.get_timeseries(item_id, "7d")
                    time.sleep(PAUSE_SECONDS)

                    d_rows = daily_rows(item_id, daily_points)
                    h_rows, gap_rows = hourly_rows(item_id, hourly_points)

                    with conn.cursor() as cur:
                        if d_rows:
                            cur.executemany(DAILY_UPSERT_SQL, d_rows)
                        if h_rows:
                            cur.executemany(HOURLY_UPSERT_SQL, h_rows)
                        if gap_rows:
                            cur.executemany(HOURLY_GAP_SQL, gap_rows)
                    conn.commit()  # this item is now saved for good

                    total_rows += len(d_rows) + len(h_rows) + len(gap_rows)
                    print(f"  [{n}/{len(todo)}] {name}: {len(d_rows)} days, "
                          f"{len(h_rows)} hours (+{len(gap_rows)} quiet hours)")

                except Exception as error:
                    # One bad item shouldn't stop the other 299. Undo this
                    # item's partial work, note it, and keep going.
                    conn.rollback()
                    failed.append(name)
                    print(f"  [{n}/{len(todo)}] {name}: FAILED ({error})")

            run.rows_written = total_rows

        if failed:
            # Raising here marks the run 'failed' in collector_runs, but
            # everything that DID work is already committed. Re-running
            # only retries the failed items.
            raise RuntimeError(
                f"{len(failed)} items failed, run again to retry them: "
                + ", ".join(failed[:10]) + (" ..." if len(failed) > 10 else "")
            )

        print(f"\nDone. {total_rows} rows saved.")


if __name__ == "__main__":
    main()
