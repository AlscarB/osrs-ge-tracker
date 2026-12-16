"""
time_queries.py

Times how long the database takes to answer the dashboard's questions,
so we can tell WHERE a slow page spends its time instead of guessing.

HOW TO RUN:   python -m tracker.time_queries

WHAT IT MEASURES
----------------
1. Opening a connection (3 tries). This is the cost the dashboard used
   to pay on every single query.
2. One round trip on an open connection ("SELECT 1"). This is the
   cheapest possible question: pure network travel time, no real work.
3. Every view in sql/views.sql, read the way the dashboard reads it:
   in full ("SELECT * FROM view"), or for one item where the dashboard
   only ever asks for one item (see HOW_THE_DASHBOARD_READS).
   Anything much slower than the round trip is the database doing real
   work, and is a candidate for pre-computing into a summary table.

READING THE RESULTS
-------------------
- This runs from YOUR PC. The live dashboard runs on Streamlit's
  servers, which are further from Singapore, so their connection and
  round-trip times will be bigger than yours. The QUERY work time
  (each view's time minus one round trip) is about the same from
  anywhere.
- Each view is read twice and the faster time is kept. The first read
  can be slowed by the database warming up.
"""

import time

from tracker.db import get_connection
from tracker.setup_db import EXPECTED_VIEWS

SLOW_SECONDS = 1.0   # views slower than this get a "SLOW" tag

# Some views are never read in full by the dashboard: it only ever asks
# for ONE item's rows. Reading all of v_hourly would mostly time the
# download of thousands of rows nobody looks at, so these are timed the
# way the Items page actually uses them (4151 = Abyssal whip).
HOW_THE_DASHBOARD_READS = {
    "v_hourly": "SELECT * FROM v_hourly WHERE item_id = 4151 "
                "AND ts >= UTC_TIMESTAMP() - INTERVAL 7 DAY",
    "v_daily": "SELECT * FROM v_daily WHERE item_id = 4151 "
               "AND day >= UTC_DATE() - INTERVAL 365 DAY",
    "v_update_impact": "SELECT * FROM v_update_impact WHERE item_id = 4151",
    # The dashboard never reads this slow view: it reads the table the
    # weekly job saves its answer into. So time that instead.
    "v_ge_index_history": "SELECT * FROM ge_index_history",
}


def timed(fn) -> tuple[float, object]:
    """Run fn() and return (seconds taken, fn's result)."""
    start = time.perf_counter()
    result = fn()
    return time.perf_counter() - start, result


def main() -> None:
    # --- 1. Opening connections ---------------------------------------
    connect_times = []
    for _ in range(3):
        seconds, conn = timed(get_connection)
        connect_times.append(seconds)
        conn.close()
    print(f"Opening a connection:      {min(connect_times):.2f}s best, "
          f"{max(connect_times):.2f}s worst (3 tries)")

    with get_connection() as conn:
        with conn.cursor() as cur:
            # --- 2. One round trip ------------------------------------
            def select_one():
                cur.execute("SELECT 1")
                return cur.fetchall()
            trip = min(timed(select_one)[0] for _ in range(5))
            print(f"One round trip (SELECT 1): {trip:.2f}s\n")

            # --- 3. Every view ----------------------------------------
            results = []
            for view in EXPECTED_VIEWS:
                sql = HOW_THE_DASHBOARD_READS.get(view, f"SELECT * FROM {view}")

                def read_view():
                    cur.execute(sql)   # built only from our own list of names
                    return cur.fetchall()
                try:
                    first, rows = timed(read_view)
                    second, _ = timed(read_view)
                    results.append((min(first, second), view, len(rows)))
                except Exception as e:
                    print(f"  {view}: FAILED ({e})")

    print(f"{'View':<30} {'Time':>7} {'Rows':>9}")
    for seconds, view, rows in sorted(results, reverse=True):
        tag = "  SLOW" if seconds >= SLOW_SECONDS else ""
        print(f"{view:<30} {seconds:>6.2f}s {rows:>9,}{tag}")

    total = sum(r[0] for r in results)
    print(f"\nAll views one after another: {total:.2f}s. "
          f"The slowest single view: {results and max(results)[0]:.2f}s.")
    print("Views tagged SLOW are worth pre-computing into a table in the hourly job.")


if __name__ == "__main__":
    main()
