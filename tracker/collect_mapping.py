"""
collect_mapping.py

Loads the full item list from the API into the items table.

HOW TO RUN:   python -m tracker.collect_mapping
HOW OFTEN:    once a day (batch 4 schedules it). New items only appear
              with game updates, so hourly would be wasted effort.

WHAT IT DOES
------------
- New items get inserted.
- Existing items get their details refreshed (Jagex sometimes changes
  buy limits or alch values).
- It NEVER touches is_tracked, tracked_reason or first_seen. Those are
  OUR columns, not the API's, so a refresh must not reset them.

"UPSERT"
--------
INSERT ... ON DUPLICATE KEY UPDATE means "insert this row, but if an
item with this item_id already exists, update these columns instead".
People call it an upsert (update + insert). One statement handles both
new and existing items, and running it twice gives the same result.
"""

from tracker import api
from tracker.db import get_connection
from tracker.run_log import JobRun

# Note: VALUES(column) inside the UPDATE part means "the value we tried
# to insert". Newer MySQL prefers a different syntax for this, but
# VALUES() works on TiDB, MySQL 8 and MariaDB alike, so we use it.
UPSERT_SQL = """
INSERT INTO items
    (item_id, name, examine, members, buy_limit, value, low_alch, high_alch, icon)
VALUES
    (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    name      = VALUES(name),
    examine   = VALUES(examine),
    members   = VALUES(members),
    buy_limit = VALUES(buy_limit),
    value     = VALUES(value),
    low_alch  = VALUES(low_alch),
    high_alch = VALUES(high_alch),
    icon      = VALUES(icon)
"""


# The longest text each column can hold (see the items table in
# sql/schema.sql). Keep these in step with the schema.
MAX_LENGTH = {"name": 100, "examine": 1000, "icon": 100}


def fit(item: dict, field: str) -> str | None:
    """
    Return item[field], trimmed to fit its column if it's too long.

    WHY: all 4,682 items are saved in one go, so ONE item with text
    that's too long used to fail the whole refresh (this happened on
    12 Dec 2026 with a long examine text). Now that item's text gets
    cut short and a warning is printed instead, and every other item
    still saves. A trimmed examine text is a much smaller problem than
    no refresh at all. The warning in the run log says to widen the
    column if it keeps happening.
    """
    value = item.get(field)
    limit = MAX_LENGTH[field]
    if value is not None and len(value) > limit:
        print(f"  WARNING: item {item['id']} ({item.get('name')}): {field} is "
              f"{len(value)} characters, the column holds {limit}. Trimmed to fit.")
        return value[:limit]
    return value


def build_rows(mapping: list[dict]) -> list[tuple]:
    """
    Convert API entries into tuples in the same order as UPSERT_SQL's
    columns. .get() returns None for missing keys, and None becomes
    NULL in the database, which our schema allows for those columns.
    """
    rows = []
    for item in mapping:
        rows.append((
            item["id"],                     # every item has an id
            fit(item, "name"),              # and a name
            fit(item, "examine"),
            bool(item.get("members", False)),
            item.get("limit"),              # missing on some items
            item.get("value"),
            item.get("lowalch"),
            item.get("highalch"),
            fit(item, "icon"),
        ))
    return rows


def main() -> None:
    with JobRun("mapping") as run:
        print("Fetching item mapping from the wiki...")
        mapping = api.get_mapping()
        rows = build_rows(mapping)
        print(f"Got {len(rows)} items. Saving to database...")

        with get_connection() as conn:
            with conn.cursor() as cur:
                # executemany() sends all ~4,400 rows in a few big
                # batches rather than 4,400 separate round trips to
                # Singapore. That's the difference between a couple of
                # seconds and several minutes.
                cur.executemany(UPSERT_SQL, rows)
            conn.commit()  # save everything in one go

        run.rows_written = len(rows)


if __name__ == "__main__":
    main()
