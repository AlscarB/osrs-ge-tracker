-- =====================================================================
-- cleanup_snapshots.sql : the 14-day retention policy for raw snapshots
-- =====================================================================
-- Run by:  python -m tracker.summarise_panel  (straight after summarising)
-- Params:  %(keep_days)s = keep raw snapshots at least this long (14)
--          %(days)s      = the summary's re-build window (3), see below
--
-- WHY DELETE AT ALL
-- Raw snapshots are about 60,000 rows a day. Kept forever that's over
-- 20 million rows a year, too much for the free database. The summary
-- table (daily_player_gains) is the permanent record, so old raw rows
-- can go once they're no longer needed.
--
-- THE CATCH: A GAIN NEEDS ITS EARLIER SNAPSHOT
-- A gain is "this snapshot minus the one before it". Say a player has
-- snapshot A from 20 days ago and snapshot B from today. Today's summary
-- counts B minus A. If we then deleted A just for being old, TOMORROW's
-- summary (which re-builds the last few days) would find B with nothing
-- before it, and that gain would drop out of today's totals.
--
-- THE RULE
-- An old snapshot can only go once the gain that depends on it is final,
-- meaning the NEXT snapshot after it is older than the re-build window.
-- For each player we find "settled_at": their newest snapshot from
-- BEFORE the re-build window. Then we delete snapshots that are both
--   * older than keep_days, and
--   * older than settled_at.
-- The settled snapshot itself always stays, as the starting point for
-- that player's next gain.
--
-- WHY A TEMPORARY TABLE
-- MySQL won't let a DELETE read the same table it's deleting from in
-- a subquery (error 1093). So the settled times go into a temporary
-- table first. A temporary table only exists for this one connection
-- and disappears when the connection closes.
-- =====================================================================

DROP TEMPORARY TABLE IF EXISTS settled_snapshots;

CREATE TEMPORARY TABLE settled_snapshots (
    player_id   INT UNSIGNED NOT NULL PRIMARY KEY,
    settled_at  DATETIME     NOT NULL
);

INSERT INTO settled_snapshots (player_id, settled_at)
SELECT player_id, MAX(snapshot_at)
FROM player_snapshots
WHERE snapshot_at < UTC_DATE() - INTERVAL %(days)s DAY
GROUP BY player_id;

DELETE s
FROM player_snapshots s
JOIN settled_snapshots x ON x.player_id = s.player_id
WHERE s.snapshot_at < UTC_TIMESTAMP() - INTERVAL %(keep_days)s DAY
  AND s.snapshot_at < x.settled_at;

DROP TEMPORARY TABLE settled_snapshots;
