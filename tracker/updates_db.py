"""
updates_db.py

Shared rules for saving news posts into game_updates, used by both
collect_news.py (the live feed) and backfill_updates.py (the wiki
history), plus the one-off dedupe_updates.py cleanup. Keeping the
rules in one place means all three always agree.

THE DUPLICATE PROBLEM
---------------------
The same post can reach us two ways, and the two copies DON'T match
exactly. Real examples found in our data:

  Wiki:  "The Graveyard – Quest Month Week IV"     25 Nov
  Feed:  "The Graveyard | Quest Month Week IV"     25 Nov
         (the wiki uses a dash where the feed uses a pipe)

  Wiki:  "November 28th Downtime"                  30 Nov
  Feed:  "November 28th Downtime"                  28 Nov
         (same title, dates 2 days apart)

Links differ too (runescape.com vs the wiki), so the UNIQUE url column
can't catch these.

THE FIX
-------
1. Compare SIMPLIFIED titles. normalize_title() lowercases the title
   and turns all punctuation into spaces, so both Graveyard titles
   become "the graveyard quest month week iv".
2. Allow a few days' difference in date (DATE_WINDOW_DAYS).
3. When a feed post matches a wiki row, the FEED WINS on date and
   category, because the feed comes straight from Jagex. We keep the
   existing row and correct it, rather than adding a second one.
"""

import re
import unicodedata
from datetime import datetime, timedelta

DATE_WINDOW_DAYS = 3

INSERT_SQL = """
INSERT INTO game_updates (title, published_at, url, category, source)
VALUES (%s, %s, %s, %s, %s)
"""

# Rows close enough in date to possibly be the same post. We then
# compare simplified titles in Python, because "simplify the title"
# is much easier to write in Python than in SQL.
CANDIDATES_SQL = """
SELECT update_id, title, url, source, published_at
FROM game_updates
WHERE url = %s
   OR published_at BETWEEN %s AND %s
"""

CORRECT_FROM_FEED_SQL = """
UPDATE game_updates
SET published_at = %s, category = %s
WHERE update_id = %s
"""


def normalize_title(title: str) -> str:
    """
    Simplify a title so small formatting differences don't matter.

    "The Graveyard – Quest Month Week IV" -> "the graveyard quest month week iv"
    "The Reaper’s Raffle | Hardcore Worlds" -> "the reaper s raffle hardcore worlds"

    Steps:
      1. NFKC normalisation: converts lookalike Unicode characters to
         their plain forms (e.g. a non-breaking space becomes a normal
         space).
      2. Lowercase everything.
      3. "&" becomes "and", so "A & B" matches "A and B".
      4. Anything that isn't a letter or digit becomes a space.
         (\\W in a regex means "not a word character".)
      5. Squash runs of spaces into one and trim the ends.
    """
    text = unicodedata.normalize("NFKC", title).lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[\W_]+", " ", text)
    return text.strip()


def find_match(cur, title: str, published_at: datetime, url: str) -> dict | None:
    """
    Return the existing row that's the same post, or None.
    Same post = same URL, OR same simplified title within the date window.
    """
    window = timedelta(days=DATE_WINDOW_DAYS)
    cur.execute(CANDIDATES_SQL, (url, published_at - window, published_at + window))
    wanted = normalize_title(title)
    for row in cur.fetchall():
        if row["url"] == url or normalize_title(row["title"]) == wanted:
            return row
    return None


def save_update_if_new(cur, title: str, published_at: datetime,
                       url: str, category: str, source: str) -> bool:
    """
    Insert one post unless it's already stored.
    Returns True if it was inserted, False if it matched an existing row.

    If a FEED post matches a WIKI (backfill) row, the wiki row's date
    and category get corrected to the feed's official values.

    cur: an open database cursor. The CALLER commits, so a whole batch
         of posts is saved together.
    """
    title = title.strip()
    match = find_match(cur, title, published_at, url)

    if match is None:
        # title[:255] and url[:500] match the column sizes in schema.sql,
        # so an unusually long title gets trimmed instead of crashing.
        cur.execute(INSERT_SQL, (title[:255], published_at, url[:500], category, source))
        return True

    if source == "news_feed" and match["source"] == "backfill":
        cur.execute(CORRECT_FROM_FEED_SQL, (published_at, category, match["update_id"]))
    return False
