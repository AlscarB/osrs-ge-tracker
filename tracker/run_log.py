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

WHY THE LOG HAS ITS OWN CONNECTION
----------------------------------
The job's main connection has autocommit OFF, so when a job fails we
roll back (undo) its half-finished data. If the log row shared that
connection, the rollback would wipe the 'failed' record too, and
you'd never know it failed. So the log uses a separate connection with
autocommit ON, meaning each log update saves instantly and stays saved
whatever happens to the job's data.
"""

import traceback

from tracker.db import get_connection

# TEXT columns can hold a lot, but there's no point storing a giant
# error dump. 2,000 characters is plenty to see what went wrong.
MAX_ERROR_LENGTH = 2000


class JobRun:
    def __init__(self, job_name: str):
        self.job_name = job_name
        self.rows_written = 0   # the job sets this before finishing
        self.run_id = None
        self._conn = None

    def __enter__(self):
        self._conn = get_connection()
        self._conn.autocommit(True)  # each log write saves straight away
        with self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO collector_runs (job_name, status) VALUES (%s, 'running')",
                (self.job_name,),
            )
            # lastrowid = the AUTO_INCREMENT id the database just gave us
            self.run_id = cur.lastrowid
        print(f"[{self.job_name}] run {self.run_id} started")
        return self

    def __exit__(self, exc_type, exc_value, exc_traceback):
        # Python calls this when the "with" block ends.
        # exc_type is None if the block finished without an error.
        try:
            with self._conn.cursor() as cur:
                if exc_type is None:
                    cur.execute(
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
                    # Turn the error into readable text, last part kept
                    # because that's where the actual cause usually is.
                    details = "".join(
                        traceback.format_exception(exc_type, exc_value, exc_traceback)
                    )
                    cur.execute(
                        """
                        UPDATE collector_runs
                        SET status = 'failed', finished_at = CURRENT_TIMESTAMP,
                            rows_written = %s, error_message = %s
                        WHERE run_id = %s
                        """,
                        (self.rows_written, details[-MAX_ERROR_LENGTH:], self.run_id),
                    )
                    print(f"[{self.job_name}] run {self.run_id} FAILED: {exc_value}")
        finally:
            # Always close the log connection, even if the update failed.
            self._conn.close()

        # Returning False tells Python NOT to swallow the error, so it
        # keeps going up and the script exits as failed.
        return False
