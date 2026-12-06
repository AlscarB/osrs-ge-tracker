"""
updates_db.py

One shared function for saving a news post into game_updates, used by
both collect_news.py (the live feed) and backfill_updates.py (the wiki
history). Keeping it in one place means both follow the same rules.

THE DUPLICATE PROBLEM
---------------------
The same post can reach us two ways with DIFFERENT links:
  - the news feed links to   secure.runescape.com/m=news/...
  - the wiki links to        oldschool.runescape.wiki/w/Update:...
The url column is UNIQUE, but that can't catch this, because the two
links are different text. So before inserting, we also check for a
post with the SAME TITLE on the SAME DAY. If one exists, we skip it.

Our database collation (utf8mb4_general_ci, set in schema.sql) is
case-insensitive ("ci"), so "Out Today" and "out today" count as the
same title without any extra work.
"""

from datetime import datetime

EXISTS_SQL = """
SELECT 1 FROM game_updates
WHERE url = %s
   OR (title = %s AND DATE(published_at) = %s)
LIMIT 1
"""

INSERT_SQL = """
INSERT INTO game_updates (title, published_at, url, category, source)
VALUES (%s, %s, %s, %s, %s)
"""


def save_update_if_new(cur, title: str, published_at: datetime,
                       url: str, category: str, source: str) -> bool:
    """
    Insert one post unless it's already stored.
    Returns True if it was inserted, False if it was a duplicate.

    cur: an open database cursor. The CALLER commits, so a whole batch
         of posts is saved together.
    """
    title = title.strip()
    cur.execute(EXISTS_SQL, (url, title, published_at.date()))
    if cur.fetchone():
        return False
    # title[:255] and url[:500] match the column sizes in schema.sql, so
    # an unusually long title gets trimmed instead of crashing the run.
    cur.execute(INSERT_SQL, (title[:255], published_at, url[:500], category, source))
    return True
