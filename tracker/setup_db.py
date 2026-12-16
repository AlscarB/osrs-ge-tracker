"""
setup_db.py

Builds the database: tables (sql/schema.sql) and analysis views
(sql/views.sql), then checks everything was created.

HOW TO RUN (from the project's top folder, with the venv active):

    python -m tracker.setup_db

Safe to run as many times as you like:
  - schema.sql only uses "CREATE ... IF NOT EXISTS", so existing
    tables and data are left alone.
  - views.sql uses "CREATE OR REPLACE VIEW". A view stores no data
    (it's a saved query), so replacing one never loses anything.
    Re-run this script whenever views.sql changes.
"""

from tracker.db import get_connection
from tracker.run_sql import run_sql_file

EXPECTED_TABLES = [
    "items", "price_hourly", "price_daily", "player_counts",
    "game_updates", "flags", "collector_runs",
    "tracked_players", "player_snapshots", "daily_player_gains",
    "schema_migrations", "update_top_movers", "price_history", "ge_index_history",
]

EXPECTED_VIEWS = [
    "v_hourly", "v_daily", "v_item_latest", "v_movers", "v_volatility_30d",
    "v_update_impact", "v_update_top_movers", "v_flags_detail", "v_pipeline_health",
    "v_skill_focus_week", "v_skill_focus_week_by_band", "v_boss_focus_week", "v_panel_activity",
    "v_alch_profit", "v_ge_index", "v_ge_index_history",
]


def main() -> None:
    # use_database=False because osrs_tracker may not exist yet. The
    # schema's own "USE osrs_tracker" switches into it, and that stays
    # in effect for the views that follow on the same connection.
    with get_connection(use_database=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION() AS version")
            print(f"Connected. Server version: {cur.fetchone()['version']}\n")

        print("Tables (schema.sql):")
        run_sql_file(conn, "schema.sql")
        print("\nViews (views.sql):")
        run_sql_file(conn, "views.sql")
        conn.commit()

        # ---- Final check: did everything actually get created? ----
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME AS name, TABLE_TYPE AS type
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = 'osrs_tracker'
                """
            )
            found = {(row["name"], row["type"]) for row in cur.fetchall()}

    tables = {name for name, kind in found if kind == "BASE TABLE"}
    views = {name for name, kind in found if kind == "VIEW"}
    missing = [t for t in EXPECTED_TABLES if t not in tables] + \
              [v for v in EXPECTED_VIEWS if v not in views]

    print()
    if missing:
        print(f"PROBLEM: these are missing: {', '.join(missing)}")
        raise SystemExit(1)  # exit code 1 = failed (GitHub Actions reads this)

    print(f"All {len(EXPECTED_TABLES)} tables and {len(EXPECTED_VIEWS)} views are in place.")
    print("Database setup complete.")


if __name__ == "__main__":
    main()
