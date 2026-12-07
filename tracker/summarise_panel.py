"""
summarise_panel.py

Turns raw panel snapshots into the permanent daily summary, then
applies the 14-day retention policy to the raw snapshots.
All the logic is in two .sql files, this runs them and logs it:

    sql/summarise_panel.sql    snapshots -> daily_player_gains
    sql/cleanup_snapshots.sql  delete raw snapshots no longer needed

HOW TO RUN:   python -m tracker.summarise_panel
              python -m tracker.summarise_panel --days 30   (rebuild more)
HOW OFTEN:    daily, straight after the snapshot (.github/workflows/panel.yml)

ORDER MATTERS
-------------
Summarise first, clean up second, and both on the SAME connection:
  - the cleanup only deletes snapshots whose gains are final, which
    relies on the summary having just been built
  - the cleanup uses a temporary table, which only exists on the
    connection that made it
"""

import argparse

from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.run_sql import run_sql_file

KEEP_DAYS = 14   # keep raw snapshots at least this long


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarise panel gains and clean up old snapshots.")
    parser.add_argument("--days", type=int, default=3,
                        help="how many recent days to rebuild, including today (default 3, max 30)")
    args = parser.parse_args()
    if not 1 <= args.days <= 30:
        parser.error("--days must be between 1 and 30")

    # The cleanup must never delete anything the rebuild window still
    # needs, so its window can't be shorter than the summary's.
    params = {"days": args.days, "keep_days": max(KEEP_DAYS, args.days + 1)}

    with JobRun("summarise_panel") as run:
        with get_connection() as conn:
            (summary_rows,) = run_sql_file(conn, "summarise_panel.sql", params, verbose=False)
            conn.commit()

            # cleanup_snapshots.sql has 5 statements, and the DELETE is
            # the 4th, so its row count is the number of snapshots removed.
            cleanup_counts = run_sql_file(conn, "cleanup_snapshots.sql", params, verbose=False)
            deleted = cleanup_counts[3]
            conn.commit()

            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n, MIN(snapshot_at) AS oldest FROM player_snapshots")
                left = cur.fetchone()

        # MySQL reports 1 per inserted row and 2 per updated row, so the
        # summary figure is "rows affected", not an exact count.
        print(f"  Summary rebuilt for the last {args.days} day(s): {summary_rows} rows affected.")
        print(f"  Cleanup removed {deleted:,} old snapshot rows. "
              f"{left['n']:,} remain, oldest from {left['oldest']}.")
        run.rows_written = max(summary_rows, 0)


if __name__ == "__main__":
    main()
