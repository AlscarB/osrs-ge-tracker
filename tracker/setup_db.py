"""
setup_db.py

Builds the database and tables by running sql/schema.sql, then checks
that everything was created properly.

HOW TO RUN (from the project's top folder, with the venv active):

    python -m tracker.setup_db

It is safe to run as many times as you like. The schema only uses
"CREATE ... IF NOT EXISTS", so existing tables and data are left alone.

WHY A PYTHON SCRIPT INSTEAD OF PASTING INTO MYSQL WORKBENCH?
------------------------------------------------------------
You COULD paste schema.sql into Workbench and it would work. Doing it
in Python as well means:
  1. It doubles as a connection test for the exact code the collector
     will use, so if this works, the collector can connect too.
  2. Anyone who clones your repo can rebuild the database with one
     command, which is something interviewers like to see.
"""

from pathlib import Path

from tracker.db import get_connection

# Path to schema.sql, worked out relative to THIS file so it works no
# matter which folder you run the command from.
# __file__ = .../osrs-ge-tracker/tracker/setup_db.py
# .parent  = .../osrs-ge-tracker/tracker
# .parent  = .../osrs-ge-tracker   (the project's top folder)
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"

# The tables we expect to exist afterwards. Used for the final check.
EXPECTED_TABLES = [
    "items",
    "price_hourly",
    "price_daily",
    "player_counts",
    "game_updates",
    "flags",
    "collector_runs",
]


def split_sql_statements(sql_text: str) -> list[str]:
    """
    Turn the whole schema file into a list of single SQL statements.

    PyMySQL can only run ONE statement per execute() call, so we need
    to split the file up. Steps:
      1. Throw away comment lines (lines starting with "--").
      2. Split what is left at every semicolon.
      3. Drop any empty bits (e.g. after the very last semicolon).

    This simple approach is why schema.sql has a rule that comments
    must never contain a semicolon.
    """
    kept_lines = []
    for line in sql_text.splitlines():
        if line.strip().startswith("--"):
            continue  # skip comment lines
        kept_lines.append(line)

    cleaned = "\n".join(kept_lines)
    statements = [part.strip() for part in cleaned.split(";")]
    return [s for s in statements if s]  # remove empty strings


def main() -> None:
    print(f"Reading schema from: {SCHEMA_PATH}")
    statements = split_sql_statements(SCHEMA_PATH.read_text(encoding="utf-8"))
    print(f"Found {len(statements)} SQL statements to run.\n")

    # use_database=False because osrs_tracker may not exist yet.
    # The schema's own "USE osrs_tracker" statement switches into it.
    with get_connection(use_database=False) as conn:
        with conn.cursor() as cur:
            # Quick sanity check that we are talking to the server.
            cur.execute("SELECT VERSION() AS version")
            print(f"Connected. Server version: {cur.fetchone()['version']}\n")

            for number, statement in enumerate(statements, start=1):
                # Show the first line of each statement so you can see
                # progress, e.g. "CREATE TABLE IF NOT EXISTS items (".
                first_line = statement.splitlines()[0]
                print(f"  [{number}/{len(statements)}] {first_line}")
                cur.execute(statement)

        # CREATE statements save straight away in MySQL, but we commit
        # anyway so the script is correct if data inserts get added later.
        conn.commit()

        # ---- Final check: did every table actually get created? ----
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME AS table_name
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = 'osrs_tracker'
                """
            )
            found = {row["table_name"] for row in cur.fetchall()}

    missing = [t for t in EXPECTED_TABLES if t not in found]
    print()
    if missing:
        print(f"PROBLEM: these tables are missing: {', '.join(missing)}")
        raise SystemExit(1)  # exit code 1 = failed (GitHub Actions reads this)

    print(f"All {len(EXPECTED_TABLES)} tables are in place:")
    for table in EXPECTED_TABLES:
        print(f"  - {table}")
    print("\nDatabase setup complete.")


# This block only runs when the file is run directly (python -m ...),
# not when another file imports something from it.
if __name__ == "__main__":
    main()
