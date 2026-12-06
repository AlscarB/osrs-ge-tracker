"""
api.py

Everything that talks to the OSRS Wiki Real-time Prices API lives here.
The collector scripts call these functions and never build web
requests themselves, so the API rules only need getting right once.

THE WIKI'S RULES (from their Acceptable Use Policy)
---------------------------------------------------
1. Always send a descriptive User-Agent. Python's default one is
   blocked outright, so without this every request would fail.
2. Get all items in ONE request rather than looping item by item.
3. Don't hammer the API. We make a handful of requests an hour, and
   wait a second between them anyway, to be a good neighbour.

WHY A "SESSION"
---------------
requests.Session() keeps one connection open and reuses it, instead
of opening a new connection for every request. It also lets us set
the User-Agent header once, and every request through the session
gets it automatically.
"""

import time
from urllib.parse import quote

import requests

from tracker import config

# How long to wait for the wiki to answer before giving up (seconds).
# The /mapping response is close to 1 MB, so we allow a fair while.
REQUEST_TIMEOUT = 30

# If a request fails, try again this many times in total.
MAX_ATTEMPTS = 3

# One shared session for the whole script run.
_session = requests.Session()
_session.headers.update({"User-Agent": config.USER_AGENT})


def _get_json(path: str, params: dict | None = None):
    """
    Make one GET request to the prices API and return the decoded JSON.

    path:   the endpoint, e.g. "/1h" or "/mapping"
    params: optional query parameters, e.g. {"timestamp": 1796266800}

    RETRIES WITH BACKOFF
    --------------------
    Websites occasionally fail for a moment (a server restarting, a
    network blip). Rather than failing the whole hourly run, we try up
    to 3 times, waiting longer after each failure: 2 seconds, then 4.
    Waiting longer each time is called "exponential backoff" and gives
    a struggling server room to recover instead of piling on.
    """
    url = config.PRICES_API_BASE + path
    last_error = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = _session.get(url, params=params, timeout=REQUEST_TIMEOUT)
            # raise_for_status() turns error codes (404, 500 etc) into a
            # Python exception, so they get caught and retried below.
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as error:
            # RequestException = network problems and error codes.
            # ValueError       = the reply was not valid JSON.
            last_error = error
            if attempt < MAX_ATTEMPTS:
                wait = 2 ** attempt  # 2 seconds, then 4 seconds
                print(f"  Request to {path} failed ({error}). "
                      f"Retrying in {wait}s (attempt {attempt}/{MAX_ATTEMPTS})")
                time.sleep(wait)

    # Every attempt failed. Raise an error so the run gets logged as
    # 'failed' in collector_runs and GitHub Actions marks it red.
    raise RuntimeError(
        f"Prices API request to {path} failed after {MAX_ATTEMPTS} attempts: {last_error}"
    )


def get_mapping() -> list[dict]:
    """
    Get the full item list (about 4,400 items).

    Each entry looks like:
        {"id": 4151, "name": "Abyssal whip", "examine": "...",
         "members": true, "limit": 70, "value": 120001,
         "lowalch": 48000, "highalch": 72000, "icon": "Abyssal whip.png"}

    Some keys are missing on some items (e.g. "limit"), so the caller
    must use .get() rather than assuming every key is there.
    """
    data = _get_json("/mapping")
    if not isinstance(data, list) or len(data) == 0:
        raise RuntimeError("Mapping endpoint returned no items. Something is wrong upstream.")
    return data


def get_hourly_prices(timestamp: int) -> tuple[int, dict]:
    """
    Get average prices and volumes for EVERY item for one hour.

    timestamp: Unix time (seconds since 1 Jan 1970, UTC) of the START
               of the hour we want. Must be a whole hour.

    Returns (hour_start, data) where data looks like:
        {"4151": {"avgHighPrice": 1500000, "highPriceVolume": 40,
                  "avgLowPrice": 1490000, "lowPriceVolume": 55}, ...}

    Note the item IDs are text keys ("4151"), not numbers, because
    JSON object keys are always text.

    An item is LEFT OUT of data entirely if nobody traded it that hour.
    A price can also be null if only one side (buy or sell) traded.
    """
    payload = _get_json("/1h", params={"timestamp": timestamp})
    # The response repeats the hour it covers. Fall back to the one we
    # asked for if it is ever missing.
    hour_start = payload.get("timestamp", timestamp)
    return hour_start, payload.get("data", {})


def get_timeseries(item_id: int, lookback: str) -> list[dict]:
    """
    Get price history for ONE item.

    lookback: how far back to go. We use two values:
        "1y" -> about 365 points, one per DAY
        "7d" -> about 168 points, one per HOUR
    (The wiki says the spacing between points may change without
    notice, so backfill.py checks the actual spacing it gets back.)

    Each point looks like:
        {"timestamp": 1764374400, "avgHighPrice": 1333089,
         "avgLowPrice": 1307973, "highPriceVolume": 2521,
         "lowPriceVolume": 2764}

    This is the ONE place we request item by item, because there's no
    "all items" version of history. That's why backfill.py runs once,
    slowly, with a pause between every request.
    """
    payload = _get_json("/timeseries", params={"id": item_id, "lookback": lookback})
    return payload.get("data", [])


def wiki_icon_url(icon_filename: str | None) -> str | None:
    """
    Turn an icon filename from /mapping into a full image link.

    "Abyssal whip.png" -> https://oldschool.runescape.wiki/images/Abyssal_whip.png

    The wiki stores files with underscores instead of spaces. quote()
    then makes any other odd characters (apostrophes, brackets) safe to
    put in a link, e.g. "Zulrah's scales" becomes "Zulrah%27s_scales".

    The dashboard will use this to show the item sprite next to each
    name. We link to the wiki's copy rather than downloading the images
    ourselves, and the README credits the wiki and Jagex.
    """
    if not icon_filename:
        return None
    return "https://oldschool.runescape.wiki/images/" + quote(icon_filename.replace(" ", "_"))
