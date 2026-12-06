"""
detect_flags.py

Runs sql/detect_flags.sql: finds volume spikes and big price moves,
saves them to the flags table, and links them to game updates.
All the detection logic is in the .sql file, this runs it and logs it.

HOW TO RUN:   python -m tracker.detect_flags             (last 1 day)
              python -m tracker.detect_flags --days 365  (scan history)
HOW OFTEN:    hourly (.github/workflows/hourly.yml), right after the
              price collector and the daily rollup.

THE HISTORY SCAN
----------------
Run once with --days 365 to flag the whole year of backfilled history.
Price jumps/drops will cover the full year (daily data). Volume spikes
only cover the last week or so, because that's how far back our
hourly data goes. They'll build up from here on.
"""

import argparse

from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.run_sql import run_sql_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect unusual market moves.")
    parser.add_argument("--days", type=int, default=1,
                        help="how many days back to look for new flags (default 1, max 400)")
    args = parser.parse_args()
    if not 1 <= args.days <= 400:
        parser.error("--days must be between 1 and 400")

    # The SQL needs to READ further back than it FLAGS, so every checked
    # row has enough history before it to compare against.
    # We do that maths here in Python and hand the SQL plain numbers,
    # because TiDB only accepts a plain number after INTERVAL, not a
    # sum like "INTERVAL (365 + 8) DAY". (MySQL and MariaDB allow the
    # sum, which is why this only showed up on the real database.)
    params = {
        "days": args.days,
        "volume_read_days": args.days + 8,    # 7 days of hourly history + 1 spare
        "price_read_days": args.days + 40,    # 30 days of daily history + spare
    }

    with JobRun("detect_flags") as run:
        with get_connection() as conn:
            volume, price, linked = run_sql_file(
                conn, "detect_flags.sql", params=params, verbose=False
            )
            conn.commit()

            # Quick summary of what's in the table now.
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT flag_type, COUNT(*) AS n, SUM(update_id IS NOT NULL) AS linked
                    FROM flags GROUP BY flag_type ORDER BY flag_type
                    """
                )
                totals = cur.fetchall()

        print(f"  Looked back {args.days} day(s).")
        print(f"  New volume spikes: {volume}   New price moves: {price}   "
              f"Newly linked to updates: {linked}")
        for row in totals:
            print(f"  Total {row['flag_type']}: {row['n']} ({row['linked']} linked to an update)")

        run.rows_written = volume + price


if __name__ == "__main__":
    main()
