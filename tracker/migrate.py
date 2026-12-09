"""
migrate.py

Applies database migrations: the numbered .sql files in sql/migrations/
that change the LIVE database's structure (see the notes on the
schema_migrations table in sql/schema.sql).

HOW TO RUN:   python -m tracker.migrate

WHAT IT DOES
------------
1. Makes sure the schema_migrations table exists.
2. Lists the files in sql/migrations/ in name order (001_..., 002_...).
3. Skips any that schema_migrations says were already applied.
4. Runs each new one, then records it, so it's never run twice.

Safe to run any time: with nothing new to apply it just says so.

A NOTE ON SAFETY
----------------
In MySQL-style databases, structure changes (ALTER, CREATE, RENAME,
DROP) save immediately and can't be rolled back like normal data
changes. So a migration is only recorded AFTER every statement in it
has succeeded. If one fails part way, it stays unrecorded.

IF A MIGRATION FAILS PART WAY: don't just run this again. Read the
error, check which statements in the file already took effect (e.g.
SHOW TABLES), and fix things up first. Most steps are safe to repeat,
but not all of them: in 001, re-running after a failure between the two
RENAME statements would throw away the copied rows.
"""

from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.run_sql import SQL_DIR, run_sql_file

MIGRATIONS_DIR = SQL_DIR / "migrations"


def main() -> None:
    files = sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))

    with JobRun("migrate") as run:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    " filename VARCHAR(100) NOT NULL,"
                    " applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                    " PRIMARY KEY (filename))"
                )
                cur.execute("SELECT filename FROM schema_migrations")
                applied = {row["filename"] for row in cur.fetchall()}
            conn.commit()

            pending = [f for f in files if f not in applied]
            if not pending:
                print(f"Database is up to date ({len(applied)} migration(s) already applied).")
                return

            for filename in pending:
                print(f"Applying {filename}:")
                run_sql_file(conn, f"migrations/{filename}")
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (filename,))
                conn.commit()
                print(f"  {filename} applied.\n")

        print(f"Done. {len(pending)} migration(s) applied.")
        run.rows_written = len(pending)


if __name__ == "__main__":
    main()
