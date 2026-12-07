-- =====================================================================
-- summarise_panel.sql : raw panel snapshots -> daily_player_gains
-- =====================================================================
-- Run by:  python -m tracker.summarise_panel   (daily, after the snapshot)
-- Param:   %(days)s = how many recent days to (re)build, including
--          today. Re-building recent days means a snapshot that arrives
--          late still gets counted. Safe to repeat: it's an upsert.
--
-- HOW A GAIN IS WORKED OUT
-- LAG(value) gives the same player's previous value for the same
-- metric (PARTITION BY player_id, metric), going back in time order
-- (ORDER BY snapshot_at). The gain is this value minus that one.
--
-- DATA SAFETY RULES
--   * No previous value means no gain. That covers a player's first
--     snapshot, AND a metric that was unranked (-1, so never stored)
--     before. Without this rule, a player newly ranked in a skill would
--     look like they gained their whole total in one day.
--   * Negative gains are skipped. XP and kill counts can only go up,
--     so a drop means bad data (for example a WOM correction).
--
-- The inner query reads every stored snapshot, not just recent ones,
-- because a player's previous snapshot can be weeks old. That's fine:
-- the 14-day cleanup keeps the table small.
-- =====================================================================

INSERT INTO daily_player_gains
    (day, rank_band, metric, metric_type, players_measured, players_gained, total_gain)
SELECT
    DATE(g.snapshot_at),
    p.rank_band,
    g.metric,
    g.metric_type,
    -- DISTINCT in case one player has 2 new snapshots on the same day
    COUNT(DISTINCT g.player_id),
    COUNT(DISTINCT CASE WHEN g.gain > 0 THEN g.player_id END),
    SUM(g.gain)
FROM (
    SELECT
        player_id,
        snapshot_at,
        metric,
        metric_type,
        value - LAG(value) OVER (PARTITION BY player_id, metric ORDER BY snapshot_at) AS gain
    FROM player_snapshots
) g
JOIN tracked_players p ON p.player_id = g.player_id
WHERE g.gain IS NOT NULL
  AND g.gain >= 0
  AND g.snapshot_at >= UTC_DATE() - INTERVAL %(days)s DAY
GROUP BY DATE(g.snapshot_at), p.rank_band, g.metric, g.metric_type
ON DUPLICATE KEY UPDATE
    players_measured = VALUES(players_measured),
    players_gained   = VALUES(players_gained),
    total_gain       = VALUES(total_gain);
