"""
collect_news.py

Saves new posts from the official OSRS news feed into game_updates.

HOW TO RUN:   python -m tracker.collect_news
HOW OFTEN:    daily (.github/workflows/daily.yml). The feed holds the
              latest 15 posts and Jagex posts a few a week, so daily
              never misses anything.

WHAT RSS IS
-----------
RSS (Really Simple Syndication) is a standard XML format websites use
to publish a list of their latest posts. Each post is an <item> with
child tags like <title>, <link>, <category> and <pubDate>. Because
it's a standard, Python's built-in XML reader handles it and we don't
need an extra package.

Posts with category "Game Updates" are the ones the analysis uses to
line up price moves with updates. Everything else is saved too (it's
cheap and might be useful), but the dashboard filters to updates.

DATES
-----
pubDate looks like "Fri, 04 Dec 2026 00:00:00 GMT". Jagex only fills
in the date (the time is always midnight), so updates are known to
the day, not the hour.
"""

import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import timezone

from tracker import api
from tracker.db import get_connection
from tracker.run_log import JobRun
from tracker.updates_db import save_update_if_new

FEED_URL = "https://secure.runescape.com/m=news/latest_news.rss"


def parse_feed(xml_text: str) -> list[dict]:
    """
    Turn the RSS XML into a list of simple dictionaries.

    findtext("title") returns the text inside <title>, or the default
    we give it if the tag is missing.
    """
    root = ET.fromstring(xml_text)
    posts = []
    # ".//item" means "every <item> tag anywhere inside the document".
    for item in root.iterfind(".//item"):
        title = item.findtext("title", default="").strip()
        link = item.findtext("link", default="").strip()
        pub_date = item.findtext("pubDate", default="").strip()
        if not (title and link and pub_date):
            continue  # skip anything incomplete rather than guess

        # parsedate_to_datetime understands the email-style date format
        # RSS uses. Convert to UTC and drop the time zone label, since
        # we store all times as plain UTC.
        published = parsedate_to_datetime(pub_date).astimezone(timezone.utc).replace(tzinfo=None)

        posts.append({
            "title": title,
            "url": link,
            "published_at": published,
            "category": item.findtext("category", default="").strip() or "News",
        })
    return posts


def main() -> None:
    with JobRun("news") as run:
        xml_text = api.get_page(FEED_URL, params={"oldschool": "true"})
        posts = parse_feed(xml_text)
        if not posts:
            raise RuntimeError("The news feed had no posts. The feed format may have changed.")

        added = 0
        with get_connection() as conn:
            with conn.cursor() as cur:
                for post in posts:
                    if save_update_if_new(cur, post["title"], post["published_at"],
                                          post["url"], post["category"], "news_feed"):
                        added += 1
                        print(f"  NEW  {post['published_at']:%Y-%m-%d}  "
                              f"[{post['category']}] {post['title']}")
            conn.commit()

        print(f"  {len(posts)} posts in feed, {added} new.")
        run.rows_written = added


if __name__ == "__main__":
    main()
