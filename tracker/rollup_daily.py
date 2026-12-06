"""
rollup_daily.py

Runs sql/rollup_daily.sql: turns finished days of hourly prices into
daily rows in price_daily. All the logic is in the .sql file, this
just runs it on a schedule and logs the run.

HOW TO RUN:   python -m tracker.rollup_daily
              python -m tracker.rollup_daily --days 8   (catch-up)
HOW OFTEN:    hourly (.github/workflows/hourly.yml). It only touches
              FINISHED days, so most runs just refresh yesterday,
              which takes a moment.
"""

import argparse

from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.run_sql import run_sql_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Roll hourly prices up into daily rows.")
    parser.add_argument("--days", type=int, default=2,
                        help="how many finished days to (re)build (default 2, max 30)")
    args = parser.parse_args()
    if not 1 <= args.days <= 30:
        parser.error("--days must be between 1 and 30")

    with JobRun("rollup_daily") as run:
        with get_connection() as conn:
            counts = run_sql_file(conn, "rollup_daily.sql", params={"days": args.days})
            conn.commit()

        # Note on the number: MySQL reports 1 for each row inserted and
        # 2 for each row updated, so this is "rows affected", not an
        # exact count of rows.
        print(f"  Rolled up the last {args.days} finished day(s): {counts[0]} rows affected.")
        run.rows_written = max(counts[0], 0)


if __name__ == "__main__":
    main()
