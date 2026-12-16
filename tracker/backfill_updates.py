"""
backfill_updates.py

Loads the past year or so of game updates from the OSRS Wiki, so they
line up with the year of price history from backfill.py.

HOW TO RUN:   python -m tracker.backfill_updates                  2025 and 2026
              python -m tracker.backfill_updates --from-year 2015 every year since 2015
HOW OFTEN:    once. Safe to re-run: duplicates are skipped.

--from-year was added with the price history back to 2015
(backfill_history.py), so the long-run GE index chart can mark game
updates all the way back.

WHERE THE DATA COMES FROM
-------------------------
The wiki has a page per year (e.g. "2026") listing every news post:
  - a heading for each month (December, November, ...)
  - under it, one line per post: "1st – The Graveyard and TFA Tweaks"
  - game updates are shown in BOLD, everything else is normal text
  - each title links to that post's own wiki page (Update:...)

We read it through the wiki's API (api.php, action=parse), which hands
back the page's HTML. That's the approved way for scripts to read the
wiki. BeautifulSoup then lets us walk through the HTML tags.

Bold entries are saved with category "Game Updates" (the same category
name the official news feed uses), and the rest as "News".
"""

import argparse
import re
import time
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from tracker import api
from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.updates_db import save_update_if_new

YEARS = [2025, 2026]
WIKI_BASE = "https://oldschool.runescape.wiki"

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]

# Matches the day at the start of a line: "1st", "22nd", "3rd", "28th".
# ^ means "at the very start". (\d{1,2}) captures 1 or 2 digits.
DAY_PATTERN = re.compile(r"^\s*(\d{1,2})(?:st|nd|rd|th)\b")


def parse_year_page(html: str, year: int) -> list[dict]:
    """
    Walk the year page top to bottom and pull out every post.

    HOW THE WALK WORKS
    ------------------
    find_all(["h2", "li"]) returns every month heading and every list
    line IN THE ORDER THEY APPEAR on the page. So we keep track of "the
    last month heading we passed", and each line after it belongs to
    that month. Any h2 that isn't a month name (like "References") sets
    the month back to None, so lines under it get ignored. Lines before
    the first month heading (e.g. a contents box) are ignored too.
    """
    soup = BeautifulSoup(html, "html.parser")
    posts = []
    month = None

    for tag in soup.find_all(["h2", "li"]):
        if tag.name == "h2":
            # Use only the first word, in case the heading carries extra
            # text like "[edit]" links next to the month name.
            words = tag.get_text(" ", strip=True).split()
            first = words[0] if words else ""
            month = MONTHS.index(first) + 1 if first in MONTHS else None
            continue
        if month is None:
            continue

        day_match = DAY_PATTERN.match(tag.get_text(" ", strip=True))
        # The post title is the link to its Update: page.
        link = tag.find("a", href=re.compile(r"Update:"))
        if not day_match or not link:
            continue  # not a news line

        try:
            published = datetime(year, month, int(day_match.group(1)))
        except ValueError:
            continue  # an impossible date like 31 February, skip it

        # Bold check: the wiki may put the bold tag around the link
        # (<b><a>..</a></b>) or inside it (<a><b>..</b></a>), so check
        # both. <strong> is another HTML tag for bold, checked as well.
        is_game_update = (link.find_parent(["b", "strong"]) is not None
                          or link.find(["b", "strong"]) is not None)

        posts.append({
            "title": link.get_text(" ", strip=True),
            "url": WIKI_BASE + link["href"],
            "published_at": published,
            "category": "Game Updates" if is_game_update else "News",
        })
    return posts


def main() -> None:
    parser = argparse.ArgumentParser(description="Load past game updates from the OSRS Wiki.")
    parser.add_argument("--from-year", type=int,
                        help="load every year from this one to now (e.g. 2015)")
    args = parser.parse_args()
    this_year = datetime.now(timezone.utc).year
    years = list(range(args.from_year, this_year + 1)) if args.from_year else YEARS

    with JobRun("backfill_updates") as run:
        added = 0
        empty_years = []
        with get_connection() as conn:
            for i, year in enumerate(years):
                if i > 0:
                    time.sleep(1)  # polite pause between requests
                payload = api.get_wiki_json({
                    "action": "parse",
                    "page": str(year),
                    "prop": "text",
                    "format": "json",
                    "formatversion": "2",       # simpler reply layout
                    "disableeditsection": "1",  # leave out "[edit]" links
                })
                if "error" in payload:
                    raise RuntimeError(f"Wiki API error for {year}: {payload['error']}")

                posts = parse_year_page(payload["parse"]["text"], year)
                updates = sum(1 for p in posts if p["category"] == "Game Updates")
                print(f"  {year}: found {len(posts)} posts ({updates} game updates)")
                if not posts:
                    # Older year pages may be laid out differently. Note
                    # it and carry on with the other years, rather than
                    # throwing away everything found so far.
                    print(f"  WARNING: found no posts on the {year} page. "
                          f"Its layout may be different, so it was skipped.")
                    empty_years.append(year)
                    continue

                with conn.cursor() as cur:
                    for post in posts:
                        if save_update_if_new(cur, post["title"], post["published_at"],
                                              post["url"], post["category"], "backfill"):
                            added += 1
                conn.commit()  # each year saved on its own

        print(f"  {added} new posts saved.")
        run.rows_written = added
        # Every single year coming back empty means something is wrong
        # (the wiki API or our parsing), not just one odd old page.
        if len(empty_years) == len(years):
            raise RuntimeError("Found no posts on any year page. Layout may have changed.")


if __name__ == "__main__":
    main()
