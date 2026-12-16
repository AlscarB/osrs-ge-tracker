"""
backfill_history.py

Loads each tracked item's official GE GUIDE PRICE history, back to
2015, from the Weird Gloop API into the price_history table. See TABLE
13 in sql/schema.sql for why this is kept apart from price_daily.

HOW TO RUN
----------
    python -m tracker.backfill_history            first time (or any time)
    python -m tracker.backfill_history --recent   weekly top-up

Default mode: fetches the FULL history ("all") for every tracked item
that has no history yet, and skips the rest. That makes it RESUMABLE,
like backfill.py: each item is saved on its own, so if it stops part
way (Ctrl+C, internet drops), run it again and it carries on.

--recent: as above for items with no history yet (e.g. newly tracked
items), plus the last 90 days for every other item. Guide prices for
recent days can be revised, so the top-up overwrites them. The weekly
job in .github/workflows/daily.yml runs this.

TAKES: one request per item with a 1 second pause, so about 5 to 10
minutes for 312 items. About 4,000 rows per item for the full history.

FETCH, THEN SAVE
----------------
Each item's history is fetched with NO database connection open, then
saved over a short connection. Holding a connection open during slow
web requests is what got connections dropped earlier in this project.

DATES
-----
Weird Gloop timestamps are in milliseconds and mark when Jagex's daily
GE update happened, which isn't always midnight. Each point is filed
under its UTC date. If two updates land on the same date, the later
one wins.
"""

import argparse
import time
from datetime import datetime, timezone

from tracker import api
from tracker.db import get_connection
from tracker.run_log import JobRun

PAUSE_SECONDS = 1
BATCH_ROWS = 1000   # rows per INSERT, so one statement never gets huge

UPSERT_SQL = """
INSERT INTO price_history (item_id, day, price, volume)
VALUES (%s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    price  = VALUES(price),
    -- Keep a volume we already have if this reply has none for the day.
    volume = COALESCE(VALUES(volume), volume)
"""


def read_point(point) -> tuple | None:
    """
    Pull (timestamp, price, volume) out of one Weird Gloop point.

    The API documentation describes each point as a plain list,
        [timestamp, price, volume]
    but the live API actually sends a labelled record (a dict),
        {"id": "4151", "timestamp": 1428192000000, "price": 2392144, "volume": null}
    (found on the first real run: reading point[1] from a dict failed
    with KeyError: 1). We accept BOTH shapes, so a future change either
    way doesn't break the job. Returns None if the point has no price.
    """
    if isinstance(point, dict):
        timestamp, price, volume = point.get("timestamp"), point.get("price"), point.get("volume")
    elif isinstance(point, (list, tuple)) and len(point) >= 2:
        timestamp, price = point[0], point[1]
        volume = point[2] if len(point) > 2 else None
    else:
        return None
    if timestamp is None or price is None or price <= 0:
        return None
    return timestamp, price, volume


def to_date(timestamp):
    """
    Timestamp -> its UTC date. Weird Gloop history uses milliseconds
    since 1970 (a number), but its /latest endpoint uses date text like
    "2026-12-15T22:29:00.000Z", so handle that too just in case.
    """
    if isinstance(timestamp, str):
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(timezone.utc).date()
    return datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc).date()


def to_rows(item_id: int, points: list) -> list[tuple]:
    """
    Turn Weird Gloop points into (item_id, day, price, volume) rows.

    Skips any point without a usable price. A dict keyed by day keeps
    only the LAST point for each date, since points arrive oldest first.
    """
    by_day = {}
    for point in points:
        parsed = read_point(point)
        if parsed is None:
            continue
        timestamp, price, volume = parsed
        day = to_date(timestamp)
        by_day[day] = (item_id, day, int(round(price)),
                       int(volume) if volume is not None else None)
    return list(by_day.values())


def save(rows: list[tuple]) -> None:
    """Save one item's rows over a short connection, in batches."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            for start in range(0, len(rows), BATCH_ROWS):
                cur.executemany(UPSERT_SQL, rows[start:start + BATCH_ROWS])
        conn.commit()   # the whole item at once, so "has rows" = "done"


def main() -> None:
    parser = argparse.ArgumentParser(description="Load GE guide price history from Weird Gloop.")
    parser.add_argument("--recent", action="store_true",
                        help="also refresh the last 90 days for items that already have history")
    args = parser.parse_args()

    with JobRun("backfill_history") as run:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT item_id, name FROM items WHERE is_tracked = 1 ORDER BY item_id")
                tracked = cur.fetchall()
                cur.execute("SELECT DISTINCT item_id FROM price_history")
                have_history = {row["item_id"] for row in cur.fetchall()}

        jobs = [(item, "all") for item in tracked if item["item_id"] not in have_history]
        if args.recent:
            jobs += [(item, "last90d") for item in tracked if item["item_id"] in have_history]

        if not jobs:
            print("  Every tracked item already has its history. Nothing to do.")
            return
        print(f"  {len(jobs)} items to fetch "
              f"({sum(1 for _, span in jobs if span == 'all')} full histories).")

        saved = 0
        for n, (item, span) in enumerate(jobs, start=1):
            points = api.get_guide_history(item["item_id"], span)   # no connection open
            rows = to_rows(item["item_id"], points)
            if rows:
                save(rows)
                saved += len(rows)
            if n % 25 == 0 or n == len(jobs):
                print(f"  {n}/{len(jobs)} items done, {saved:,} rows saved "
                      f"(last: {item['name']}, {len(rows):,} days)")
            time.sleep(PAUSE_SECONDS)   # one request a second, to be polite

        run.rows_written = saved
        print(f"  Done. {saved:,} rows saved.")


if __name__ == "__main__":
    main()
