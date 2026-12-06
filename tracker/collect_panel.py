"""
collect_panel.py

The daily job. Reads each panel player's latest stats from Wise Old Man
and saves them to player_snapshots, but only when WOM has a NEWER
snapshot than the last one we saved.

HOW TO RUN:   python -m tracker.collect_panel
HOW OFTEN:    daily (.github/workflows/panel.yml)
TAKES:        about 2 hours without a WOM key (because of WOM's 500 an
              hour limit), about 12 minutes with one

FETCH, THEN SAVE (never hold a connection while waiting)
--------------------------------------------------------
The first version opened one database connection at the start and kept
it for the whole run. Without a WOM key the run has to pause for about
half an hour when it hits WOM's hourly limit, the idle connection was
closed by TiDB Cloud during that pause, and the next save crashed with
"MySQL server has gone away". (The same lesson as the run log in
batch 3: cloud databases close idle connections.)

So the work is now split in two:
  1. FETCH a batch of players from WOM with NO database connection
     open. All the rate-limit waiting happens here.
  2. SAVE that batch: open a fresh connection, write everything,
     commit, close. That takes a second or two, so nothing ever sits
     idle long enough to be dropped.
A crash only loses the current batch (at most 25 players), and the next
run just picks them up again.

WHY "ONLY WHEN NEWER"
---------------------
WOM only takes a new snapshot when something updates the player (the
WOM RuneLite plugin, a clan bot, a person). If nobody has, WOM hands
back the same snapshot as yesterday. We compare its time (createdAt)
with the last one we saved (last_snapshot_at) and skip it if it isn't
newer. (Times, because WOM gives every latest snapshot the same ID of
-1, so the ID can't tell them apart.)

WHAT GETS SAVED
---------------
Every skill (experience), boss (kills), activity (score, e.g. clue
scrolls) and computed metric (ehp, ehb) that has a real value. The API
uses -1 for "unranked / unknown", and those are skipped, so -1 can never
turn into a fake gain or loss later.

FAILURES AND RETIREMENT
-----------------------
Two ways a player leaves the panel (active = 0):
  1. MISSING: WOM can't find them, or they're no longer active there
     (banned, archived). Each miss adds 1 to fail_count, a success
     resets it, and 3 misses in a row switches them off.
  2. STALE: they still exist, but WOM hasn't had a new snapshot for
     them in 30 days (see retire_stale_players below).
Either way, the daily workflow then runs build_panel, which tops the
band back up with a new player. Retired players are never picked again.
A single bad player never stops the run.
"""

from datetime import datetime, timezone

from tracker import wom
from tracker.db import get_connection
from tracker.run_log import JobRun

MAX_FAILS = 3
STALE_DAYS = 30   # no new WOM snapshot for this long = retired
BATCH_SIZE = 25   # players fetched from WOM before each save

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


def fetch_result(player: dict, now: datetime) -> dict:
    """
    STEP 1 for one player: ask WOM and decide what needs saving.
    Makes no database calls. Returns a small "to do" record:
        kind = "new"        -> save rows, update last_snapshot_at
        kind = "unchanged"  -> just record that we checked
        kind = "missing"    -> add a strike (maybe switch off)
    """
    details = wom.get_player(player["wom_id"])
    snapshot = (details or {}).get("latestSnapshot")

    if details is None or details.get("status") != "active" or not snapshot:
        # The new strike count is worked out here in Python, not in SQL.
        # In "SET fail_count = fail_count + 1, active = IF(fail_count ...)"
        # MySQL would read the ALREADY-increased count for the second
        # part and other databases may not, so the result would depend
        # on the database. Python removes the doubt.
        fails = player["fail_count"] + 1
        return {"kind": "missing", "player_id": player["player_id"],
                "fails": fails, "active": 0 if fails >= MAX_FAILS else 1}

    taken_at = parse_time(snapshot["createdAt"])
    if player["last_snapshot_at"] is None or taken_at > player["last_snapshot_at"]:
        return {"kind": "new", "player_id": player["player_id"], "taken_at": taken_at,
                "rows": snapshot_rows(player["player_id"], snapshot)}
    return {"kind": "unchanged", "player_id": player["player_id"]}


def save_batch(results: list[dict], now: datetime) -> None:
    """
    STEP 2: write a batch of fetched results using one short connection.
    Committed together, then the connection closes straight away.
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            for r in results:
                if r["kind"] == "new":
                    cur.executemany(INSERT_SQL, r["rows"])
                    cur.execute(
                        "UPDATE tracked_players SET last_snapshot_at = %s, fail_count = 0, "
                        "last_checked_at = %s WHERE player_id = %s",
                        (r["taken_at"], now, r["player_id"]))
                elif r["kind"] == "unchanged":
                    cur.execute(
                        "UPDATE tracked_players SET fail_count = 0, last_checked_at = %s "
                        "WHERE player_id = %s", (now, r["player_id"]))
                else:  # missing
                    cur.execute(
                        "UPDATE tracked_players SET fail_count = %s, active = %s, "
                        "last_checked_at = %s WHERE player_id = %s",
                        (r["fails"], r["active"], now, r["player_id"]))
        conn.commit()


def retire_stale_players() -> int:
    """
    Switch off players whose WOM data hasn't changed in STALE_DAYS.

    A player can stop giving us data without disappearing from WOM: they
    quit, take a break, or just stop using the WOM RuneLite plugin. We
    can't tell those apart, but either way their stats have stopped
    updating, so leaving them in would make the panel look like it
    trains less than it really does.

    This is the same rule build_panel uses when picking players ("WOM
    updated them recently"), applied over time, so the panel stays
    consistent. The daily workflow runs build_panel straight after this,
    which tops the band back up with a fresh player.

    COALESCE(last_snapshot_at, added_at): a player we've never had a
    snapshot for is judged from the day they were added instead.
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tracked_players SET active = 0 "
                "WHERE active = 1 "
                "  AND COALESCE(last_snapshot_at, added_at) < UTC_TIMESTAMP() - INTERVAL %s DAY",
                (STALE_DAYS,),
            )
            retired = cur.rowcount
        conn.commit()
    return retired


def main() -> None:
    with JobRun("panel_snapshots") as run:
        # A short connection just to read the list, then closed.
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT player_id, wom_id, last_snapshot_at, fail_count "
                    "FROM tracked_players WHERE active = 1 ORDER BY player_id"
                )
                players = cur.fetchall()

        if not players:
            raise RuntimeError("The panel is empty. Run python -m tracker.build_panel first.")

        print(f"Checking {len(players)} panel players "
              f"({'with' if wom.PER_HOUR is None else 'without'} a WOM API key).")

        counts = {"new": 0, "unchanged": 0, "missing": 0}
        total_rows = 0
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        batch: list[dict] = []

        for n, player in enumerate(players, start=1):
            result = fetch_result(player, now)      # WOM only, may wait
            batch.append(result)
            counts[result["kind"]] += 1
            total_rows += len(result.get("rows", []))

            # Save every BATCH_SIZE players, and whatever's left at the end.
            if len(batch) >= BATCH_SIZE or n == len(players):
                save_batch(batch, now)              # database only, quick
                batch = []

            if n % 100 == 0:
                print(f"  {n}/{len(players)} checked: {counts['new']} new, "
                      f"{counts['unchanged']} unchanged, {counts['missing']} missing")

        retired = retire_stale_players()

        print(f"\nDone. {counts['new']} new snapshots ({total_rows} rows), "
              f"{counts['unchanged']} unchanged, {counts['missing']} not found, "
              f"{retired} retired as stale.")
        run.rows_written = total_rows


if __name__ == "__main__":
    main()
