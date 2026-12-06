"""
run_log.py

Records every collector run in the collector_runs table, so you can
always see whether the pipeline is healthy.

HOW TO USE IT
-------------
Wrap the job's work in a "with" block:

    with JobRun("prices_hourly") as run:
        ... do the work ...
        run.rows_written = 300

What happens:
  - Entering the block inserts a row with status 'running'.
  - Leaving normally updates it to 'success' with the row count.
  - If an error happens inside, it updates it to 'failed', saves the
    error message, then LETS THE ERROR CARRY ON so the script still
    crashes with a non-zero exit code. GitHub Actions uses that exit
    code to mark the run red and email you.

This "with" pattern is called a context manager. It is the same thing
that makes "with open(file)" close files for you automatically.

WHY EACH LOG WRITE OPENS ITS OWN SHORT CONNECTION
-------------------------------------------------
Two reasons:

1. Separate from the job's connection. The job's connection has
   autocommit OFF, so when a job fails we roll back (undo) its
   half-finished data. If the log shared that connection, the rollback
   would wipe the 'failed' record too, and you'd never know it failed.

2. Not held open while the job runs. The first version opened one log
   connection at the start and reused it at the end. During the
   backfill, that connection sat idle for minutes, TiDB Cloud closed
   it, and the final "success" update crashed with "Lost connection to
   MySQL server". Cloud databases close idle connections to save
   resources, so the rule is: don't hold a connection you're not
   using. Opening one for each write costs a fraction of a second,
   which is nothing for a job that runs once an hour.
"""

import traceback

from tracker.db import get_connection

# TEXT columns can hold a lot, but there's no point storing a giant
# error dump. 2,000 characters is plenty to see what went wrong.
MAX_ERROR_LENGTH = 2000


def _write(sql: str, params: tuple) -> int:
    """
    Open a connection, run one statement, save it, close it.
    Returns lastrowid (the new AUTO_INCREMENT id for an INSERT).
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            new_id = cur.lastrowid
        conn.commit()
    return new_id


class JobRun:
    def __init__(self, job_name: str):
        self.job_name = job_name
        self.rows_written = 0   # the job sets this before finishing
        self.run_id = None

    def __enter__(self):
        self.run_id = _write(
            "INSERT INTO collector_runs (job_name, status) VALUES (%s, 'running')",
            (self.job_name,),
        )
        print(f"[{self.job_name}] run {self.run_id} started")
        return self

    def __exit__(self, exc_type, exc_value, exc_traceback):
        # Python calls this when the "with" block ends.
        # exc_type is None if the block finished without an error.
        try:
            if exc_type is None:
                _write(
                    """
                    UPDATE collector_runs
                    SET status = 'success', finished_at = CURRENT_TIMESTAMP,
                        rows_written = %s
                    WHERE run_id = %s
                    """,
                    (self.rows_written, self.run_id),
                )
                print(f"[{self.job_name}] run {self.run_id} succeeded, "
                      f"{self.rows_written} rows written")
            else:
                # Turn the error into readable text. We keep the END of
                # it, because that's where the actual cause usually is.
                details = "".join(
                    traceback.format_exception(exc_type, exc_value, exc_traceback)
                )
                _write(
                    """
                    UPDATE collector_runs
                    SET status = 'failed', finished_at = CURRENT_TIMESTAMP,
                        rows_written = %s, error_message = %s
                    WHERE run_id = %s
                    """,
                    (self.rows_written, details[-MAX_ERROR_LENGTH:], self.run_id),
                )
                print(f"[{self.job_name}] run {self.run_id} FAILED: {exc_value}")
        except Exception as log_error:
            # If even the log update fails (database briefly down), say so
            # but don't hide the job's own result. The run row will be
            # left as 'running', which itself flags that something broke.
            print(f"[{self.job_name}] WARNING: could not update run log: {log_error}")
            if exc_type is None:
                # The job worked but logging didn't. Fail the script so
                # GitHub Actions flags it and we notice.
                raise

        # Returning False tells Python NOT to swallow the job's error, so
        # it keeps going up and the script exits as failed.
        return False
