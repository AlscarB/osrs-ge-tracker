"""
dedupe_updates.py

ONE-OFF CLEANUP. Removes the duplicate posts that got into game_updates
before the smarter duplicate check in updates_db.py existed.

HOW TO RUN:   python -m tracker.dedupe_updates
              Safe to run more than once: the second run finds nothing.

WHAT IT DOES
------------
For every post that came from the news feed, it looks for a wiki
(backfill) post that is the same post, using the SAME rules as
updates_db.py: simplified title, within 3 days.

When it finds a pair:
  - the wiki row is KEPT, and its date and category are corrected to
    the feed's official values
  - the feed row is DELETED

Why keep the wiki row and not the feed row? Either would do, but this
way the result is identical to what the new check does for posts
arriving from now on. Same rule, same outcome, whichever order the
data turned up in.
"""

from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.updates_db import DATE_WINDOW_DAYS, normalize_title


def main() -> None:
    with JobRun("dedupe_updates") as run:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT update_id, title, published_at, category, source "
                    "FROM game_updates ORDER BY update_id"
                )
                rows = cur.fetchall()

            feed_rows = [r for r in rows if r["source"] == "news_feed"]
            wiki_rows = [r for r in rows if r["source"] == "backfill"]

            removed = 0
            with conn.cursor() as cur:
                for feed in feed_rows:
                    key = normalize_title(feed["title"])
                    for wiki in wiki_rows:
                        days_apart = abs((feed["published_at"] - wiki["published_at"]).days)
                        if days_apart <= DATE_WINDOW_DAYS and normalize_title(wiki["title"]) == key:
                            # Correct the wiki row with the feed's official values...
                            cur.execute(
                                "UPDATE game_updates SET published_at = %s, category = %s "
                                "WHERE update_id = %s",
                                (feed["published_at"], feed["category"], wiki["update_id"]),
                            )
                            # ...then delete the feed copy.
                            cur.execute("DELETE FROM game_updates WHERE update_id = %s",
                                        (feed["update_id"],))
                            print(f"  merged: '{feed['title']}' into '{wiki['title']}' "
                                  f"(dates {feed['published_at']:%d %b} / {wiki['published_at']:%d %b})")
                            removed += 1
                            break  # this feed row is handled, move to the next
            conn.commit()

        print(f"  {removed} duplicates removed.")
        run.rows_written = removed


if __name__ == "__main__":
    main()
