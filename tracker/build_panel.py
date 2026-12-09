"""
build_panel.py

Picks the panel of players whose training we follow, and saves them to
tracked_players. Run it once. It's safe to run again: it only tops up
bands that are short (for example after players get switched off).

HOW TO RUN:   python -m tracker.build_panel
TAKES:        roughly 10 to 15 minutes without a WOM key, 2 with one

HOW PLAYERS ARE PICKED
----------------------
Wise Old Man ranks regular accounts by EHP (efficient hours played).
We split that ranking into 4 bands and pick 250 players from each:

    top_10k     ranks 1 to 10,000          very experienced players
    10k_100k    ranks 10,001 to 100,000
    100k_500k   ranks 100,001 to 500,000
    500k_plus   ranks 500,001 to 2,000,000 more casual players

Ironman accounts get 3 more groups of 250, one per type (standard,
hardcore, ultimate), each sampled across that type's whole leaderboard:

    iron_standard   iron_hardcore   iron_ultimate

That makes 1,750 players in total.

A hardcore ironman who dies becomes a standard ironman on WOM. They stay
in the iron_hardcore group they were picked into, because the group
records how the account was sampled, not what it is today.

For each group, we jump to a RANDOM spot in that rank range, read one
page of 50 players, and keep up to 5 of them that meet our rules. Then
we jump somewhere else and repeat. Picking a few players from many
random spots gives a much more representative sample than taking 250
players in a row, who would all be almost identical.

WHO COUNTS AS USABLE
--------------------
  - status "active" on WOM (not archived, banned or flagged)
  - WOM updated them in the last 3 days. Their data only refreshes
    when something (the WOM RuneLite plugin, a clan bot, a person)
    updates them. Players nobody updates would look like they never
    train, which would skew the results.

LIMITATION (worth being upfront about)
--------------------------------------
This is a sample of players TRACKED ON WISE OLD MAN, who are probably
more engaged than the average player. The dashboard and README say so.
"""

import random
from datetime import datetime, timedelta, timezone

from tracker import wom
from tracker.db import get_connection
from tracker.run_log import JobRun

PER_BAND = 250
PER_PAGE_PICKS = 5         # max players kept from any one page
PAGE_SIZE = 50
MAX_PAGES_PER_BAND = 150   # give up on a band after this many pages
FRESH_DAYS = 3

# (group name, WOM account type, first rank offset, last rank offset)
#
# MAINS are split into 4 bands by rank, so experienced and casual
# players can be compared.
# IRONMEN are one group per account type, each sampled across that
# type's WHOLE leaderboard. Their leaderboards are much smaller than the
# main one, so splitting them further would leave thin groups.
# The ironman end points are deliberately generous guesses: when a page
# comes back empty, the builder shrinks the range to where players
# actually exist (see "Learn from it" below).
BANDS = [
    ("top_10k",       "regular",  0,       10_000),
    ("10k_100k",      "regular",  10_000,  100_000),
    ("100k_500k",     "regular",  100_000, 500_000),
    ("500k_plus",     "regular",  500_000, 2_000_000),
    ("iron_standard", "ironman",  0,       1_000_000),
    ("iron_hardcore", "hardcore", 0,       500_000),
    ("iron_ultimate", "ultimate", 0,       300_000),
]


def is_usable(player: dict, cutoff: datetime) -> bool:
    """Active on WOM and updated recently (see the notes at the top)."""
    if player.get("status") != "active" or not player.get("updatedAt"):
        return False
    # WOM times look like "2026-12-06T00:10:50.198Z". The Z means UTC;
    # fromisoformat wants "+00:00" instead, so swap it.
    updated = datetime.fromisoformat(player["updatedAt"].replace("Z", "+00:00"))
    return updated >= cutoff


def save_picks(picks: list[dict], page: list[dict], offset: int, band: str) -> int:
    """
    Save one page's picked players using a fresh, short connection.

    The connection is opened only for this quick write and then closed.
    We never keep one open while talking to WOM, because rate-limit
    pauses can last half an hour and TiDB Cloud closes idle connections
    (that exact crash happened in collect_panel.py).
    """
    added = 0
    with get_connection() as conn:
        with conn.cursor() as cur:
            for p in picks:
                # The page started at "offset", so the player's rank is
                # roughly offset + their position on the page + 1.
                approx_rank = offset + page.index(p) + 1
                cur.execute(
                    "INSERT IGNORE INTO tracked_players "
                    "(wom_id, username, rank_band, ehp_rank_at_pick) "
                    "VALUES (%s, %s, %s, %s)",
                    (p["id"], p["username"][:20], band, approx_rank),
                )
                added += cur.rowcount
        conn.commit()
    return added


def main() -> None:
    rng = random.Random()
    cutoff = datetime.now(timezone.utc) - timedelta(days=FRESH_DAYS)

    with JobRun("build_panel") as run:
        # Short connection: read the current state, then close it.
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT rank_band, COUNT(*) AS n FROM tracked_players "
                    "WHERE active = 1 GROUP BY rank_band"
                )
                have = {row["rank_band"]: row["n"] for row in cur.fetchall()}
                # Every player ever picked, including retired ones, so a
                # retired player is never picked again.
                cur.execute("SELECT wom_id FROM tracked_players")
                known_ids = {row["wom_id"] for row in cur.fetchall()}

        added_total = 0
        for band, player_type, lo, hi in BANDS:
            needed = PER_BAND - have.get(band, 0)
            if needed <= 0:
                print(f"{band}: already full ({have[band]} players)")
                continue
            print(f"{band}: need {needed} more players")

            added, pages, empty_pages = 0, 0, 0
            while added < needed and pages < MAX_PAGES_PER_BAND:
                pages += 1
                offset = rng.randrange(lo, hi - PAGE_SIZE)
                page = wom.get_leaderboard_page(offset, PAGE_SIZE, player_type)   # no connection open
                if not page:
                    # The leaderboard doesn't go this deep. Learn from
                    # it: shrink the band's range so later random picks
                    # only land where players actually exist.
                    hi = offset
                    empty_pages += 1
                    if hi - lo <= PAGE_SIZE or empty_pages >= 30:
                        print(f"  {band}: WOM's leaderboard ends around rank {offset:,}, stopping band")
                        break
                    continue

                usable = [p for p in page if is_usable(p, cutoff) and p["id"] not in known_ids]
                picks = rng.sample(usable, min(PER_PAGE_PICKS, len(usable), needed - added))
                if picks:
                    added += save_picks(picks, page, offset, band)   # quick write
                    known_ids.update(p["id"] for p in picks)

                if pages % 10 == 0:
                    print(f"  {band}: {added}/{needed} after {pages} pages")

            print(f"  {band}: added {added} players from {pages} pages")
            added_total += added

        print(f"\nPanel done. {added_total} players added.")
        run.rows_written = added_total


if __name__ == "__main__":
    main()
