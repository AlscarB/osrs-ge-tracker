"""
collect_prices.py

The hourly job. Saves average prices and volumes for every TRACKED
item into price_hourly.

HOW TO RUN:   python -m tracker.collect_prices
              python -m tracker.collect_prices --hours 24   (catch-up)
HOW OFTEN:    every hour, on GitHub Actions (.github/workflows/hourly.yml)

CATCH-UP MODE
-------------
Normally each run looks back 3 hours (see below). After a longer
outage, like your PC being off overnight before Actions was set up,
or GitHub Actions having a bad day, run it with --hours to fill the
gap, e.g. --hours 24 for the last day. The same upsert logic means
hours we already have just get refreshed, never duplicated.
Capped at 168 hours (7 days) to stop a typo like --hours 10000 from
firing off thousands of requests at the wiki.

THE "LAST 3 FINISHED HOURS" DESIGN
----------------------------------
Each run fetches the last 3 COMPLETE hours, not just the latest one.
Reasons:
  1. GitHub's scheduled jobs can start late or occasionally get
     skipped when GitHub is busy. Looking back 3 hours means one late
     or missed run doesn't leave a gap: the next run fills it in.
  2. Because price_hourly's primary key is (item_id, ts) and we
     upsert, re-saving an hour we already have just refreshes it.
     No duplicates, ever. (This is the idempotency from batch 1
     paying off.)
It costs 3 small requests an hour instead of 1. The wiki is fine
with that.

We only ask for FINISHED hours. If it's 3:20pm, the 3pm hour isn't
over yet, so its average would be based on 20 minutes of trading and
would look odd next to full hours.

TIME ZONES
----------
The API works in Unix time (UTC). We store UTC as well and only
convert to Melbourne time in the dashboard.
"""

import argparse
import time
from datetime import datetime, timezone

from tracker import api
from tracker.db import get_connection
from tracker.run_log import JobRun

DEFAULT_HOURS = 3
MAX_HOURS = 168
SECONDS_PER_HOUR = 3600

UPSERT_SQL = """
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


def last_finished_hours(count: int) -> list[int]:
    """
    Return the Unix start times of the last `count` finished hours,
    oldest first.

    Example at 15:20 UTC with count=3 -> starts of 12:00, 13:00, 14:00.

    How: integer-divide the current time by 3600 to get "how many
    whole hours since 1970", multiply back to get the start of the
    current hour (15:00), then step back one hour at a time.
    """
    now = int(time.time())
    current_hour_start = (now // SECONDS_PER_HOUR) * SECONDS_PER_HOUR
    return [current_hour_start - SECONDS_PER_HOUR * n for n in range(count, 0, -1)]


def to_utc_datetime(unix_seconds: int) -> datetime:
    """
    Unix time -> a plain datetime in UTC, ready for a DATETIME column.

    We strip the time zone label at the end (tzinfo=None) because a
    MySQL DATETIME column can't hold one. That's fine, because our
    rule is that every stored time is UTC.
    """
    return datetime.fromtimestamp(unix_seconds, tz=timezone.utc).replace(tzinfo=None)


def get_tracked_item_ids(conn) -> list[int]:
    with conn.cursor() as cur:
        cur.execute("SELECT item_id FROM items WHERE is_tracked = 1")
        return [row["item_id"] for row in cur.fetchall()]


def build_rows(hour_start: int, data: dict, tracked_ids: list[int]) -> list[tuple]:
    """
    Turn one hour of API data into rows for the tracked items.

    An item missing from `data` means nobody traded it that hour. We
    STILL save a row for it, with no prices and zero volume, because a
    quiet hour is real information: our volume spike detection needs
    the quiet hours to know what "normal" looks like.
    """
    ts = to_utc_datetime(hour_start)
    rows = []
    for item_id in tracked_ids:
        # JSON keys are text, so look the item up as "4151", not 4151.
        entry = data.get(str(item_id), {})
        rows.append((
            item_id,
            ts,
            entry.get("avgHighPrice"),           # None -> NULL if no trades
            entry.get("avgLowPrice"),
            entry.get("highPriceVolume") or 0,   # None -> 0
            entry.get("lowPriceVolume") or 0,
        ))
    return rows


def parse_args() -> argparse.Namespace:
    """
    Read options typed after the command, e.g. "--hours 24".
    argparse also gives you a free help screen:
        python -m tracker.collect_prices --help
    """
    parser = argparse.ArgumentParser(description="Collect hourly GE prices for tracked items.")
    parser.add_argument(
        "--hours", type=int, default=DEFAULT_HOURS,
        help=f"how many finished hours to look back (default {DEFAULT_HOURS}, max {MAX_HOURS})",
    )
    args = parser.parse_args()
    if not 1 <= args.hours <= MAX_HOURS:
        parser.error(f"--hours must be between 1 and {MAX_HOURS}")
    return args


def main() -> None:
    args = parse_args()
    with JobRun("prices_hourly") as run:
        with get_connection() as conn:
            tracked_ids = get_tracked_item_ids(conn)
            if not tracked_ids:
                # Fail loudly rather than "succeed" while saving nothing.
                raise RuntimeError(
                    "No items are tracked yet. Run sql/track_test_items.sql "
                    "(or the batch 3 ranking script) first."
                )
            print(f"Tracking {len(tracked_ids)} items, looking back {args.hours} hours.")

            total_rows = 0
            for i, requested_hour in enumerate(last_finished_hours(args.hours)):
                if i > 0:
                    time.sleep(1)  # be polite between requests

                hour_start, data = api.get_hourly_prices(requested_hour)
                label = to_utc_datetime(hour_start).strftime("%Y-%m-%d %H:00 UTC")

                if not data:
                    # A completely empty reply means the wiki hasn't
                    # published that hour yet. Saving it would fill the
                    # table with fake "zero trades" rows, so skip it.
                    # The next run's 3-hour look-back will pick it up.
                    print(f"  {label}: no data published yet, skipping")
                    continue

                rows = build_rows(hour_start, data, tracked_ids)
                with conn.cursor() as cur:
                    cur.executemany(UPSERT_SQL, rows)
                traded = sum(1 for r in rows if r[4] or r[5])
                print(f"  {label}: saved {len(rows)} rows ({traded} items traded)")
                total_rows += len(rows)

            # Commit once at the end: either all hours save, or (if
            # something crashes part way) none do. All or nothing.
            conn.commit()

        run.rows_written = total_rows


if __name__ == "__main__":
    main()
