-- =====================================================================
-- rollup_daily.sql
-- =====================================================================
-- Summarises finished days of price_hourly into one row per item per
-- day in price_daily (source = 'rollup').
--
-- Run by:  python -m tracker.rollup_daily        (every hour, on Actions)
-- Param:   %(days)s = how many finished days to (re)build. Hourly runs
--          use 2, which also covers a day whose last hours arrived late.
--
-- WHY A DAILY TABLE AT ALL?
-- Long-range charts and the "before vs after update" comparisons read
-- daily rows. One row per day is 24 times less to read than hourly.
--
-- VOLUME-WEIGHTED AVERAGE PRICE
-- A plain average would treat an hour with 2 trades the same as an hour
-- with 500. Instead each hour's price counts in proportion to how much
-- traded in it:
--     SUM(price x volume) / SUM(volume)
-- This is the same idea as VWAP (Volume Weighted Average Price) used in
-- real stock markets.
--
-- NEVER OVERWRITES BACKFILL
-- Rows that came from the wiki's history (source = 'backfill') are left
-- exactly as they are. Only rollup rows get refreshed on re-runs.
-- =====================================================================

INSERT INTO price_daily (item_id, day, avg_high, avg_low, high_vol, low_vol, source)
SELECT
    item_id,
    DATE(ts) AS day,
    -- NULLIF(x, 0) turns 0 into NULL, so a day with no trades on one
    -- side gives NULL instead of a divide-by-zero error.
    SUM(avg_high * high_vol) / NULLIF(SUM(CASE WHEN avg_high IS NOT NULL THEN high_vol END), 0),
    SUM(avg_low  * low_vol)  / NULLIF(SUM(CASE WHEN avg_low  IS NOT NULL THEN low_vol  END), 0),
    SUM(high_vol),
    SUM(low_vol),
    'rollup'
FROM price_hourly
-- UTC_DATE() is today in UTC. "ts < UTC_DATE()" means today, which is
-- still in progress, is never rolled up.
WHERE ts >= UTC_DATE() - INTERVAL %(days)s DAY
  AND ts <  UTC_DATE()
GROUP BY item_id, DATE(ts)
-- If the day already exists: refresh it ONLY if it's one of our rollup
-- rows. IF(condition, a, b) returns a when true, b when false, so a
-- backfill row just keeps its own values.
ON DUPLICATE KEY UPDATE
    avg_high = IF(source = 'rollup', VALUES(avg_high), avg_high),
    avg_low  = IF(source = 'rollup', VALUES(avg_low),  avg_low),
    high_vol = IF(source = 'rollup', VALUES(high_vol), high_vol),
    low_vol  = IF(source = 'rollup', VALUES(low_vol),  low_vol);
