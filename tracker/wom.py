"""
wom.py

Talks to the Wise Old Man (WOM) API, which provides OSRS player stats
through an official, documented API that developers are invited to
use. (We don't read Jagex's hiscores directly: their robots.txt asks
automated tools not to.)

THE RULES WE FOLLOW
-------------------
1. Send a descriptive User-Agent (the same one we use for the wiki),
   so WOM can contact us if anything goes wrong.
2. Stay under the rate limits:
       without a key:  20 requests a minute, 500 an hour
       with a key:     100 a minute, no hourly cap
   We aim a little BELOW each limit (18 and 480, or 90) to leave
   headroom, in case anything else shares the same connection.
3. We only READ data. We never use WOM's "update player" feature,
   because that makes WOM fetch fresh data from the hiscores for us,
   which would just be scraping the hiscores through a middleman.

THE RATE LIMITER
----------------
It remembers when each recent request was made. Before every new
request it checks:
    "have I made 18 requests in the last 60 seconds?"
    "have I made 480 in the last hour?"  (no-key mode only)
If so, it sleeps until the oldest request falls out of that window.
This is called a "sliding window" rate limiter. It spaces requests
out exactly as tightly as the rules allow, no more.
"""

import time
from collections import deque

import requests

from tracker import config

REQUEST_TIMEOUT = 30
MAX_ATTEMPTS = 5

if config.WOM_API_KEY:
    PER_MINUTE, PER_HOUR = 90, None
else:
    PER_MINUTE, PER_HOUR = 18, 480

_session = requests.Session()
_session.headers.update({"User-Agent": config.USER_AGENT})
if config.WOM_API_KEY:
    _session.headers.update({"x-api-key": config.WOM_API_KEY})

# Times of recent requests, oldest first. deque is a list that's quick
# to add to and remove from at both ends.
_recent: deque[float] = deque()


def _wait_for_slot() -> None:
    """Sleep, if needed, until another request is allowed."""
    while True:
        now = time.monotonic()
        # Forget requests older than an hour, they no longer count.
        while _recent and now - _recent[0] > 3600:
            _recent.popleft()

        in_last_minute = [t for t in _recent if now - t <= 60]
        if len(in_last_minute) >= PER_MINUTE:
            time.sleep(60 - (now - in_last_minute[0]) + 0.1)
            continue
        if PER_HOUR is not None and len(_recent) >= PER_HOUR:
            wait = 3600 - (now - _recent[0]) + 0.1
            # Show seconds for short waits, so it never says "0 minutes".
            shown = f"{wait / 60:.0f} minutes" if wait >= 90 else f"{wait:.0f} seconds"
            print(f"  Hourly limit reached, waiting {shown}...")
            time.sleep(wait)
            continue

        _recent.append(now)
        return


def _get(path: str, params: dict | None = None):
    """
    GET from WOM and return decoded JSON, or None if the thing doesn't
    exist (404, e.g. a player that's been removed).

    429 means "too many requests". WOM's reply includes a RateLimit-Reset
    header saying how many seconds until we're allowed again, so we wait
    exactly that long. That should never happen with our limiter, but if
    anything else used the same internet connection it could.
    """
    url = config.WOM_API_BASE + path
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _wait_for_slot()
        try:
            response = _session.get(url, params=params, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as error:
            if attempt == MAX_ATTEMPTS:
                raise RuntimeError(f"WOM request to {path} failed: {error}")
            time.sleep(2 ** attempt)
            continue

        if response.status_code == 404:
            return None
        if response.status_code == 429:
            wait = int(response.headers.get("RateLimit-Reset", "60")) + 1
            print(f"  WOM says slow down, waiting {wait}s")
            time.sleep(wait)
            continue
        if response.status_code >= 500 and attempt < MAX_ATTEMPTS:
            time.sleep(2 ** attempt)  # server hiccup, back off and retry
            continue

        response.raise_for_status()
        return response.json()

    raise RuntimeError(f"WOM request to {path} kept failing after {MAX_ATTEMPTS} attempts")


def get_leaderboard_page(offset: int, limit: int = 50,
                         player_type: str = "regular") -> list[dict]:
    """
    One page of the efficiency (EHP) leaderboard for one account type.
    EHP = efficient hours played, WOM's estimate of how much someone has
    played. Rank 1 has played the most. offset = how far down to start.

    player_type: WOM's account types: "regular" (a main), "ironman",
    "hardcore" (hardcore ironman) or "ultimate" (ultimate ironman).
    Each type has its own separate leaderboard.
    """
    data = _get("/efficiency/leaderboard", {
        "metric": "ehp", "playerType": player_type, "limit": limit, "offset": offset,
    })
    return data or []


def get_player(wom_id: int) -> dict | None:
    """A player's details and latest snapshot, looked up by WOM's ID."""
    return _get(f"/players/id/{wom_id}")
