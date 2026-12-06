"""
run_sql.py

A shared helper that runs a .sql file, one statement at a time.
Used by setup_db.py, rollup_daily.py and detect_flags.py.

WHY SQL LIVES IN .sql FILES
---------------------------
The analysis logic is the heart of this project, so it sits in plain
.sql files in the sql/ folder, where anyone reading the repo on GitHub
can see it without digging through Python. Python's only job is to
send those files to the database on a schedule and log the run.

PARAMETERS
----------
Some files need a value filled in, like how many days to look back.
They write it as %(days)s, and we pass {"days": 2}. PyMySQL swaps the
value in safely (it's never pasted in as raw text, which is what
prevents SQL injection).
Because of that, files run WITH parameters must not contain any other
% characters, since PyMySQL treats % as the start of a placeholder.

RULES FOR .sql FILES (because of how we split them)
---------------------------------------------------
  - Statements end with a semicolon.
  - Comments go on their own lines starting with "--".
  - Comments never contain a semicolon.
"""

from pathlib import Path

# The project's sql/ folder, found relative to this file.
SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def split_sql_statements(sql_text: str) -> list[str]:
    """
    Turn a whole .sql file into a list of single statements.

    PyMySQL can only run ONE statement per execute() call, so we:
      1. Throw away comment lines (lines starting with "--").
      2. Split what's left at every semicolon.
      3. Drop any empty bits (e.g. after the very last semicolon).
    """
    kept = [line for line in sql_text.splitlines() if not line.strip().startswith("--")]
    statements = [part.strip() for part in "\n".join(kept).split(";")]
    return [s for s in statements if s]


def run_sql_file(conn, filename: str, params: dict | None = None,
                 verbose: bool = True) -> list[int]:
    """
    Run every statement in sql/<filename> on an open connection.
    Returns how many rows each statement affected, in order.

    It does NOT commit. The caller decides when to commit, so a file
    can be all-or-nothing.
    """
    statements = split_sql_statements((SQL_DIR / filename).read_text(encoding="utf-8"))
    counts = []
    with conn.cursor() as cur:
        for number, statement in enumerate(statements, start=1):
            if verbose:
                first_line = statement.splitlines()[0]
                print(f"  [{number}/{len(statements)}] {first_line}")
            # Only pass params when we have them. With params=None,
            # PyMySQL leaves the text alone, so % signs are fine there.
            if params is None:
                cur.execute(statement)
            else:
                cur.execute(statement, params)
            counts.append(cur.rowcount)
    return counts
