"""
refresh_update_movers.py

Refreshes update_top_movers, the saved copy of the slow view
v_update_top_movers that the Updates page reads (see TABLE 12 in
sql/schema.sql for why it exists). All the SQL is in
sql/refresh_update_movers.sql; this runs it inside one transaction and
logs the run.

HOW TO RUN:   python -m tracker.refresh_update_movers
HOW OFTEN:    hourly (.github/workflows/hourly.yml), after the daily
              rollup, so it always uses the latest daily prices.
"""

from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.run_sql import run_sql_file


def main() -> None:
    with JobRun("update_movers") as run:
        with get_connection() as conn:
            try:
                # counts = rows affected by each statement:
                # [rows deleted, rows inserted]
                counts = run_sql_file(conn, "refresh_update_movers.sql")
                # Nothing is visible to the dashboard until this line.
                conn.commit()
            except Exception:
                # Undo the DELETE too, so the old rows stay in place.
                conn.rollback()
                raise

        inserted = counts[-1]
        print(f"  Saved {inserted} top movers across all game updates.")
        run.rows_written = max(inserted, 0)


if __name__ == "__main__":
    main()
