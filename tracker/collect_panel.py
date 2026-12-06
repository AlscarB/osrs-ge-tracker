"""
collect_panel.py

The daily job. Reads each panel player's latest stats from Wise Old Man
and saves them to player_snapshots, but only when WOM has a NEWER
snapshot than the last one we saved.

HOW TO RUN:   python -m tracker.collect_panel
HOW OFTEN:    daily (.github/workflows/panel.yml)
TAKES:        about 2 hours without a WOM key (because of WOM's 500 an
              hour limit), about 12 minutes with one

WHY "ONLY WHEN NEWER"
---------------------
WOM only takes a new snapshot when something updates the player (the
WOM RuneLite plugin, a clan bot, a person). If nobody has, WOM hands
back the same snapshot as yesterday. Saving it again would be pointless
duplicate data, so we compare its time (createdAt) with the last one we
saved for that player (last_snapshot_at) and skip it if it's not newer.
(We compare times because WOM gives every latest snapshot the same ID
of -1, so the ID can't tell them apart.)

WHAT GETS SAVED
---------------
Every skill (experience), boss (kills), activity (score, e.g. clue
scrolls) and computed metric (ehp, ehb) that has a real value. The API
uses -1 for "unranked / unknown", and those are skipped, so -1 can never
turn into a fake gain or loss later.

FAILURES
--------
A player who can't be found (deleted, archived) gets fail_count + 1.
After 3 misses in a row they're switched off (active = 0). One success
resets the count. A single bad player never stops the run.
"""

from datetime import datetime, timezone

from tracker import wom
from tracker.db import get_connection
from tracker.run_log import JobRun

MAX_FAILS = 3

# The 4 sections of a WOM snapshot, and which field holds the number.
SECTIONS = {
    "skills": ("skill", "experience"),
    "bosses": ("boss", "kills"),
    "activities": ("activity", "score"),
    "computed": ("computed", "value"),
}

INSERT_SQL = """
INSERT IGNORE INTO player_snapshots (player_id, snapshot_at, metric, metric_type, value)
VALUES (%s, %s, %s, %s, %s)
"""


def parse_time(text: str) -> datetime:
    """WOM time like '2026-12-06T00:10:50.198Z' -> plain UTC datetime."""
    return (datetime.fromisoformat(text.replace("Z", "+00:00"))
            .astimezone(timezone.utc).replace(tzinfo=None, microsecond=0))


def snapshot_rows(player_id: int, snapshot: dict) -> list[tuple]:
    """Flatten one WOM snapshot into (player, time, metric, type, value) rows."""
    taken_at = parse_time(snapshot["createdAt"])
    rows = []
    for section, (metric_type, field) in SECTIONS.items():
        for metric, entry in (snapshot.get("data", {}).get(section) or {}).items():
            value = entry.get(field)
            if value is None or value < 0:
                continue  # -1 = unranked/unknown, never store it
            rows.append((player_id, taken_at, metric[:40], metric_type, value))
    return rows


def main() -> None:
    with JobRun("panel_snapshots") as run:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT player_id, wom_id, last_snapshot_at, fail_count FROM tracked_players "
                    "WHERE active = 1 ORDER BY player_id"
                )
                players = cur.fetchall()

            if not players:
                raise RuntimeError("The panel is empty. Run python -m tracker.build_panel first.")

            print(f"Checking {len(players)} panel players "
                  f"({'with' if wom.PER_HOUR is None else 'without'} a WOM API key).")

            new_snapshots, unchanged, missing, total_rows = 0, 0, 0, 0
            now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

            for n, p in enumerate(players, start=1):
                details = wom.get_player(p["wom_id"])

                with conn.cursor() as cur:
                    snapshot = (details or {}).get("latestSnapshot")
                    if details is None or details.get("status") != "active" or not snapshot:
                        # Not found or no longer active: count a strike.
                        # The new count is worked out here in Python, not
                        # in SQL. In "SET fail_count = fail_count + 1,
                        # active = IF(fail_count ...)", MySQL would read the
                        # ALREADY-increased count for the second part, and
                        # other databases may not, so the result would
                        # depend on the database. Python removes the doubt.
                        fails = p["fail_count"] + 1
                        cur.execute(
                            "UPDATE tracked_players SET fail_count = %s, active = %s, "
                            "last_checked_at = %s WHERE player_id = %s",
                            (fails, 0 if fails >= MAX_FAILS else 1, now, p["player_id"]),
                        )
                        missing += 1
                    else:
                        taken_at = parse_time(snapshot["createdAt"])
                        if p["last_snapshot_at"] is None or taken_at > p["last_snapshot_at"]:
                            rows = snapshot_rows(p["player_id"], snapshot)
                            cur.executemany(INSERT_SQL, rows)
                            total_rows += len(rows)
                            new_snapshots += 1
                            cur.execute(
                                "UPDATE tracked_players SET last_snapshot_at = %s, "
                                "fail_count = 0, last_checked_at = %s WHERE player_id = %s",
                                (taken_at, now, p["player_id"]),
                            )
                        else:
                            unchanged += 1
                            cur.execute(
                                "UPDATE tracked_players SET fail_count = 0, last_checked_at = %s "
                                "WHERE player_id = %s",
                                (now, p["player_id"]),
                            )
                # Commit each player on its own, so a long run that gets
                # cut off part way keeps everything done so far.
                conn.commit()

                if n % 100 == 0:
                    print(f"  {n}/{len(players)} checked: {new_snapshots} new, "
                          f"{unchanged} unchanged, {missing} missing")

        print(f"\nDone. {new_snapshots} new snapshots ({total_rows} rows), "
              f"{unchanged} unchanged, {missing} not found.")
        run.rows_written = total_rows


if __name__ == "__main__":
    main()
