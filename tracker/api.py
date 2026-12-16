"""
api.py

Everything that fetches data from the internet lives here:
  - the OSRS Wiki Real-time Prices API (prices and item list)
  - plain web pages and feeds (world list, news feed, wiki pages)

The collector scripts call these functions and never build web
requests themselves, so the rules for being a polite visitor only need
getting right once.

THE WIKI'S RULES (from their Acceptable Use Policy)
---------------------------------------------------
1. Always send a descriptive User-Agent. Python's default one is
   blocked outright, so without this every request would fail.
2. Get all items in ONE request rather than looping item by item.
3. Don't hammer the API. We make a handful of requests an hour, and
   wait a second between them anyway, to be a good neighbour.
We send the same User-Agent to every site, so anyone running those
sites can see what our traffic is and who to contact.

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

# How long to wait for a site to answer before giving up (seconds).
# The /mapping response is close to 1 MB, so we allow a fair while.
REQUEST_TIMEOUT = 30

# If a request fails, try again this many times in total.
MAX_ATTEMPTS = 3

# One shared session for the whole script run.
_session = requests.Session()
_session.headers.update({"User-Agent": config.USER_AGENT})


def _get(url: str, params: dict | None = None) -> requests.Response:
    """
    Make one GET request and return the response. Shared by every
    function below.

    RETRIES WITH BACKOFF
    --------------------
    Websites occasionally fail for a moment (a server restarting, a
    network blip). Rather than failing the whole run, we try up to 3
    times, waiting longer after each failure: 2 seconds, then 4.
    Waiting longer each time is called "exponential backoff" and gives
    a struggling server room to recover instead of piling on.
    """
    last_error = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = _session.get(url, params=params, timeout=REQUEST_TIMEOUT)
            # raise_for_status() turns error codes (404, 500 etc) into a
            # Python exception, so they get caught and retried below.
            response.raise_for_status()
            return response
        except requests.RequestException as error:
            last_error = error
            if attempt < MAX_ATTEMPTS:
                wait = 2 ** attempt  # 2 seconds, then 4 seconds
                print(f"  Request to {url} failed ({error}). "
                      f"Retrying in {wait}s (attempt {attempt}/{MAX_ATTEMPTS})")
                time.sleep(wait)

    # Every attempt failed. Raise an error so the run gets logged as
    # 'failed' in collector_runs and GitHub Actions marks it red.
    raise RuntimeError(f"Request to {url} failed after {MAX_ATTEMPTS} attempts: {last_error}")


def _get_json(path: str, params: dict | None = None):
    """GET from the prices API and decode the JSON reply."""
    response = _get(config.PRICES_API_BASE + path, params)
    try:
        return response.json()
    except ValueError as error:
        raise RuntimeError(f"Prices API {path} did not return valid JSON: {error}")


def get_page(url: str, params: dict | None = None) -> str:
    """
    GET any web page or feed and return its text (HTML or XML).
    Used for the world list, the news feed and the wiki.
    """
    return _get(url, params).text


def get_wiki_json(params: dict) -> dict:
    """
    Call the OSRS Wiki's MediaWiki API (api.php). This is the official,
    approved way for scripts to read wiki pages, rather than scraping
    the normal page that people view in a browser.
    """
    response = _get("https://oldschool.runescape.wiki/api.php", params)
    return response.json()


# ---------------------------------------------------------------------
# Prices API
# ---------------------------------------------------------------------

def get_mapping() -> list[dict]:
    """
    Get the full item list (about 4,700 items).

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


# ---------------------------------------------------------------------
# Weird Gloop exchange history (GE guide prices back to 2015)
# ---------------------------------------------------------------------
WEIRD_GLOOP_HISTORY = "https://api.weirdgloop.org/exchange/history/osrs"


def get_guide_history(item_id: int, span: str = "all") -> list[list]:
    """
    Get an item's official GE GUIDE PRICE history from Weird Gloop, the
    OSRS Wiki's data partner (documented on the RuneScape Wiki's
    "Grand Exchange Market Watch/Usage and APIs" page).

    span:
        "all"      every recorded price, back to 2015
        "last90d"  just the last 90 days (for the weekly top-up)

    Returns a list of points. The live API sends each one as a record:
        {"id": "4151", "timestamp": <MILLISECONDS>, "price": ..., "volume": ...}
    (the docs describe plain lists instead, so backfill_history.py's
    read_point() accepts both). volume is None before about Sept 2018.

    The reply is keyed by the item ID as text, e.g. {"4151": [...]}.
    Only one item per request is allowed for history, so callers pause
    between requests. Our User-Agent (set on the shared session above)
    is sent with every request, as Weird Gloop asks.
    """
    response = _get(f"{WEIRD_GLOOP_HISTORY}/{span}", {"id": item_id})
    try:
        payload = response.json()
    except ValueError as error:
        raise RuntimeError(f"Weird Gloop history for {item_id} was not valid JSON: {error}")
    return payload.get(str(item_id), [])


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
