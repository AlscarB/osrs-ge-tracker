"""
collect_players.py

Saves how many people are playing OSRS right now, into player_counts.

HOW TO RUN:   python -m tracker.collect_players
HOW OFTEN:    every hour, right after the price collector
              (.github/workflows/hourly.yml)

WHERE THE NUMBER COMES FROM
---------------------------
The official world list page (the one you see when picking a world in
a browser). It shows:
  - a headline: "There are currently 103,737 people playing!"
  - every world with its own player count, e.g. "161 players"

We save the HEADLINE as the total, because that's Jagex's own figure.
We also add up the individual worlds and save HOW MANY worlds we found
in worlds_counted. That's a sanity check: if Jagex changes the page
layout, worlds_counted will suddenly drop, and we'll notice.
If the headline can't be found, we fall back to the sum of the worlds.
If NEITHER can be found, we fail loudly instead of saving a zero.

WHY "SCRAPING" HERE
-------------------
There's no official API for player counts, so we read the web page,
which is called scraping. It's fragile by nature (a page redesign can
break it), which is exactly why the sanity checks above exist.
One request an hour to a public page is very light use.

TIME
----
The count is saved against the START of the current hour (e.g. a
14:07 snapshot is saved as 14:00). That way it lines up neatly with
the hourly price rows when we compare them later.
"""

import re
import time

from bs4 import BeautifulSoup

from tracker import api
from tracker.collect_prices import to_utc_datetime
from tracker.db import get_connection
from tracker.run_log import JobRun

WORLD_LIST_URL = "https://oldschool.runescape.com/slu"

# REGULAR EXPRESSIONS ("regex") describe text patterns to search for.
#   \s*      = any amount of whitespace (spaces, line breaks)
#   [\d,]+   = one or more digits or commas, e.g. "103,737"
#   ( ... )  = "capture" this part so we can pull the number out
HEADLINE_PATTERN = re.compile(r"There are currently\s*([\d,]+)\s*people playing", re.IGNORECASE)
WORLD_PATTERN = re.compile(r"([\d,]+)\s*players\b", re.IGNORECASE)

UPSERT_SQL = """
INSERT INTO player_counts (ts, source, total_players, worlds_counted)
VALUES (%s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    total_players  = VALUES(total_players),
    worlds_counted = VALUES(worlds_counted)
"""


def to_int(text: str) -> int:
    """'103,737' -> 103737"""
    return int(text.replace(",", ""))


def parse_world_list(html: str) -> tuple[int, int]:
    """
    Pull (total_players, worlds_counted) out of the world list page.

    We turn the HTML into plain text first with BeautifulSoup, so the
    patterns work no matter how the numbers are wrapped in HTML tags.
    get_text(" ") puts a space between every piece of text, so
    neighbouring cells can't run together into one big number.
    """
    text = BeautifulSoup(html, "html.parser").get_text(" ")

    world_counts = [to_int(m) for m in WORLD_PATTERN.findall(text)]
    worlds_counted = len(world_counts)
    world_sum = sum(world_counts)

    headline = HEADLINE_PATTERN.search(text)
    if headline:
        total = to_int(headline.group(1))
    elif worlds_counted > 0:
        print("  Headline total not found, using the sum of all worlds instead.")
        total = world_sum
    else:
        raise RuntimeError(
            "Couldn't find any player counts on the world list page. "
            "The page layout has probably changed."
        )

    # Sanity check: the headline and the sum of worlds should be close.
    # They won't match exactly (full worlds can show "FULL" instead of a
    # number), so only warn if they're more than 20% apart.
    if headline and worlds_counted and abs(total - world_sum) > total * 0.2:
        print(f"  WARNING: headline says {total:,} but worlds add up to {world_sum:,}")

    return total, worlds_counted


def main() -> None:
    with JobRun("player_counts") as run:
        html = api.get_page(WORLD_LIST_URL)
        total, worlds = parse_world_list(html)

        # Start of the current hour, UTC (same maths as collect_prices).
        hour_start = (int(time.time()) // 3600) * 3600
        ts = to_utc_datetime(hour_start)

        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(UPSERT_SQL, (ts, "world_list", total, worlds))
            conn.commit()

        print(f"  {ts:%Y-%m-%d %H:00} UTC: {total:,} players across {worlds} worlds")
        run.rows_written = 1


if __name__ == "__main__":
    main()
