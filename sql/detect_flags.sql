-- =====================================================================
-- detect_flags.sql : find unusual market moves and record them
-- =====================================================================
-- Run by:  python -m tracker.detect_flags             (hourly, on Actions)
--          python -m tracker.detect_flags --days 365  (one-off history scan)
-- Params (worked out in detect_flags.py, see there for why):
--   %(days)s             = how far back to look for NEW flags
--   %(volume_read_days)s = days + 8, how much hourly data to READ, so
--                          the earliest hour checked still has 7 full
--                          days of history before it
--   %(price_read_days)s  = days + 40, the same idea for daily data
--                          (30 days of history plus a buffer)
--
-- Three statements:
--   1. Volume spikes  (hourly data)
--   2. Price jumps and drops  (daily data)
--   3. Link flags to the game update they line up with
--
-- INSERT IGNORE + the UNIQUE (item_id, ts, flag_type) key on flags
-- means a flag that's already recorded is quietly skipped, so every
-- run can safely re-check overlapping periods.
--
-- MEAN AND STANDARD DEVIATION WITH WINDOW FUNCTIONS
-- Each row is compared to "normal" for that item over the period just
-- BEFORE it (the frame "ROWS BETWEEN n PRECEDING AND 1 PRECEDING").
-- The row itself is left out, so a spike can't hide itself by
-- dragging its own average up.
-- Standard deviation is worked out from two averages:
--     variance = average(x squared) - (average of x) squared
--     std dev  = square root of variance
-- It's the textbook formula, written this way because plain AVG works
-- as a window function everywhere (TiDB, MySQL, MariaDB), while
-- STDDEV as a window function isn't supported everywhere.
-- GREATEST(..., 0) guards against tiny negative results from rounding.
--
-- These thresholds are first guesses, to be tuned after looking at
-- what they catch.
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. VOLUME SPIKES
-- An hour is a spike when ALL of these are true:
--   * z-score of 4 or more: volume is 4+ standard deviations above the
--     item's average for the previous 168 hours (7 days)
--   * volume is at least 3 times that average, so a near-silent item
--     going from 1 trade to 4 doesn't count
--   * there are at least 72 hours of history to compare against
-- The inner query reads volume_read_days (8 extra days) so the
-- earliest hours being checked still have a full 7 days before them.
-- ---------------------------------------------------------------------
INSERT IGNORE INTO flags (item_id, ts, flag_type, metric_value, baseline, score)
SELECT
    item_id,
    ts,
    'volume_spike',
    volume,
    base_avg,
    (volume - base_avg) / base_sd
FROM (
    SELECT
        item_id,
        ts,
        volume,
        AVG(volume) OVER (PARTITION BY item_id ORDER BY ts
                          ROWS BETWEEN 168 PRECEDING AND 1 PRECEDING) AS base_avg,
        SQRT(GREATEST(
            AVG(volume * volume) OVER (PARTITION BY item_id ORDER BY ts
                                       ROWS BETWEEN 168 PRECEDING AND 1 PRECEDING)
          - POW(AVG(volume) OVER (PARTITION BY item_id ORDER BY ts
                                  ROWS BETWEEN 168 PRECEDING AND 1 PRECEDING), 2),
            0)) AS base_sd,
        COUNT(*) OVER (PARTITION BY item_id ORDER BY ts
                       ROWS BETWEEN 168 PRECEDING AND 1 PRECEDING) AS base_n
    FROM v_hourly
    WHERE ts >= UTC_TIMESTAMP() - INTERVAL %(volume_read_days)s DAY
) s
WHERE ts >= UTC_TIMESTAMP() - INTERVAL %(days)s DAY
  AND base_n >= 72
  AND base_sd > 0
  AND (volume - base_avg) / base_sd >= 4
  AND volume >= 3 * base_avg;


-- ---------------------------------------------------------------------
-- 2. PRICE JUMPS AND DROPS
-- A day is flagged when its mid price moved, compared with the day
-- before, by more than the BIGGER of:
--   * 10 percent, or
--   * 3 times the item's own typical daily movement over the previous
--     30 days (its standard deviation of daily changes)
-- So a steady item like a Twisted bow gets flagged for a 10 percent
-- move, while a naturally jumpy cheap item needs a much bigger one.
-- Needs at least 20 days of history to judge "typical".
--
-- Inner query: daily return with LAG (today / yesterday - 1).
-- Middle query: rolling average of the return and of the squared
-- return over the previous 30 days, for the standard deviation.
-- ---------------------------------------------------------------------
INSERT IGNORE INTO flags (item_id, ts, flag_type, metric_value, baseline, score)
SELECT
    item_id,
    CAST(day AS DATETIME),
    CASE WHEN daily_return > 0 THEN 'price_jump' ELSE 'price_drop' END,
    mid,
    prev_mid,
    daily_return * 100
FROM (
    SELECT
        item_id,
        day,
        mid,
        prev_mid,
        daily_return,
        AVG(daily_return) OVER (PARTITION BY item_id ORDER BY day
                                ROWS BETWEEN 30 PRECEDING AND 1 PRECEDING) AS ret_avg,
        AVG(daily_return * daily_return) OVER (PARTITION BY item_id ORDER BY day
                                ROWS BETWEEN 30 PRECEDING AND 1 PRECEDING) AS ret_sq_avg,
        COUNT(daily_return) OVER (PARTITION BY item_id ORDER BY day
                                ROWS BETWEEN 30 PRECEDING AND 1 PRECEDING) AS ret_n
    FROM (
        SELECT
            item_id,
            day,
            mid,
            LAG(mid) OVER (PARTITION BY item_id ORDER BY day) AS prev_mid,
            mid / NULLIF(LAG(mid) OVER (PARTITION BY item_id ORDER BY day), 0) - 1 AS daily_return
        FROM v_daily
        WHERE day >= UTC_DATE() - INTERVAL %(price_read_days)s DAY
    ) r
) s
WHERE day >= UTC_DATE() - INTERVAL %(days)s DAY
  AND ret_n >= 20
  AND daily_return IS NOT NULL
  AND ABS(daily_return) >= GREATEST(0.10,
          3 * SQRT(GREATEST(ret_sq_avg - ret_avg * ret_avg, 0)));


-- ---------------------------------------------------------------------
-- 3. LINK FLAGS TO GAME UPDATES
-- A flag is linked to a game update if it happened on the update day
-- or up to 2 days after. If two updates qualify, the most recent one
-- wins (ORDER BY ... DESC LIMIT 1).
-- Only flags with no link yet are checked, and this runs every time,
-- so a flag gets linked even if the update post arrives a day late.
-- ---------------------------------------------------------------------
UPDATE flags f
SET f.update_id = (
    SELECT u.update_id
    FROM game_updates u
    WHERE u.category = 'Game Updates'
      AND DATE(f.ts) BETWEEN DATE(u.published_at)
                         AND DATE(u.published_at) + INTERVAL 2 DAY
    ORDER BY u.published_at DESC
    LIMIT 1
)
WHERE f.update_id IS NULL;
