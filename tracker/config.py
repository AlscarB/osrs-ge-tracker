"""
config.py

Loads all settings (database login, API contact details) in one place.

WHERE SETTINGS COME FROM
------------------------
- On your PC: from a file called ".env" in the project's top folder.
  That file holds your real password, so it is listed in .gitignore and
  never gets uploaded to GitHub. ".env.example" is the safe template
  that DOES get uploaded, so other people can see which settings exist.
- On GitHub Actions: from "repository secrets" that we will set up in
  batch 4. GitHub hands those to the script as environment variables,
  so this same code works in both places without any changes.

WHY ONE CONFIG FILE
-------------------
Every other script imports its settings from here. If a setting is
missing, we stop straight away with a clear message, instead of
failing later with a confusing database or network error.
"""

import os

# python-dotenv reads the .env file and copies each line into the
# environment variables, as if you had set them in the terminal.
# If there is no .env file (like on GitHub Actions) it does nothing,
# and the real environment variables are used instead.
from dotenv import load_dotenv

load_dotenv()


def _require(name: str) -> str:
    """
    Get a required setting, or stop with a helpful error.

    The leading underscore in the name is a Python convention meaning
    "this is only used inside this file".
    """
    value = os.getenv(name)
    if value is None or value.strip() == "":
        raise RuntimeError(
            f"Missing setting '{name}'. "
            f"Copy .env.example to .env and fill it in "
            f"(or add it as a GitHub secret when running on Actions)."
        )
    return value.strip()


# ---------------------------------------------------------------------
# Database settings (from the TiDB Cloud "Connect" screen)
# ---------------------------------------------------------------------
DB_HOST = _require("TIDB_HOST")
# TiDB uses port 4000, not MySQL's usual 3306, so that is the default.
DB_PORT = int(os.getenv("TIDB_PORT", "4000"))
DB_USER = _require("TIDB_USER")
DB_PASSWORD = _require("TIDB_PASSWORD")
DB_NAME = os.getenv("TIDB_DATABASE", "osrs_tracker")

# ---------------------------------------------------------------------
# Prices API settings
# ---------------------------------------------------------------------
# Base URL for the OSRS Wiki real-time prices API (version 2).
PRICES_API_BASE = "https://prices.runescape.wiki/api/v2/osrs"

# The wiki REQUIRES a descriptive User-Agent that says what the tool is
# and how to contact you. Python's default User-Agent is blocked.
# The contact goes in .env so it is easy to change in one place.
CONTACT = _require("CONTACT")
USER_AGENT = f"osrs-ge-tracker - {CONTACT}"

# ---------------------------------------------------------------------
# Wise Old Man API settings (player training data)
# ---------------------------------------------------------------------
WOM_API_BASE = "https://api.wiseoldman.net/v2"

# OPTIONAL. Without a key, WOM allows 20 requests a minute and 500 an
# hour. With a free key (requested on the WOM Discord) it's 100 a minute
# with no hourly cap. tracker/wom.py reads this and paces itself to
# match, so the code works either way, just faster with a key.
WOM_API_KEY = (os.getenv("WOM_API_KEY") or "").strip() or None
