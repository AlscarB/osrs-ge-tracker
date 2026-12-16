"""
refresh_index_history.py

Re-saves the long-run GE index (back to 2015) into ge_index_history,
from the slow view v_ge_index_history. See TABLE 14 in sql/schema.sql.

HOW TO RUN:   python -m tracker.refresh_index_history
HOW OFTEN:    weekly (.github/workflows/daily.yml), straight after the
              price history top-up. Also run it once by hand after the
              first backfill_history.
"""

from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.run_sql import run_sql_file


def main() -> None:
    with JobRun("index_history") as run:
        with get_connection() as conn:
            try:
                # counts = rows affected by each statement: [deleted, inserted]
                counts = run_sql_file(conn, "refresh_index_history.sql")
                conn.commit()   # nothing is visible to the dashboard until here
            except Exception:
                conn.rollback()   # undo the DELETE too, keeping the old rows
                raise
        print(f"  Saved {counts[-1]:,} days of the long-run index.")
        run.rows_written = max(counts[-1], 0)


if __name__ == "__main__":
    main()
