-- =====================================================================
-- views.sql : the analysis layer
-- =====================================================================
-- A VIEW is a saved SELECT query with a name. It stores no data of its
-- own. Every time something reads from a view, the database runs the
-- query underneath against the latest data. So the dashboard can just
-- say "SELECT * FROM v_movers" and always get fresh numbers, while all
-- the actual logic lives here in one readable file.
--
-- Run by:  python -m tracker.setup_db  (re-run it whenever this changes)
-- CREATE OR REPLACE makes every statement safe to re-run.
--
-- SHARED IDEAS USED BELOW
-- * MID PRICE: halfway between the instant-buy price (avg_high) and
--   the instant-sell price (avg_low). If only one side traded, use that
--   side on its own. COALESCE(a, b, c) returns the first non-NULL value.
-- * ALL TIMES ARE UTC. The dashboard converts to Melbourne time.
-- * WINDOW FUNCTIONS: a function with OVER (...) looks at OTHER rows
--   related to the current one without collapsing them into groups.
--   LAG(x) = the value of x on the previous row. ROW_NUMBER() = 1, 2, 3
--   counting down a ranked list. PARTITION BY = restart for each item
--   (or each update).
-- =====================================================================


-- ---------------------------------------------------------------------
-- v_hourly / v_daily : the price tables plus mid price and total volume
-- Small helper views so every other view uses one definition of "mid".
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_hourly AS
SELECT
    item_id,
    ts,
    avg_high,
    avg_low,
    COALESCE((avg_high + avg_low) / 2, avg_high, avg_low) AS mid,
    high_vol + low_vol AS volume
FROM price_hourly;

CREATE OR REPLACE VIEW v_daily AS
SELECT
    item_id,
    day,
    avg_high,
    avg_low,
    COALESCE((avg_high + avg_low) / 2, avg_high, avg_low) AS mid,
    high_vol + low_vol AS volume,
    source
FROM price_daily;


-- ---------------------------------------------------------------------
-- v_item_latest : one row per tracked item, its most recent hour
-- ---------------------------------------------------------------------
-- FLIPPING MATHS (buy low, sell high):
--   buy_price  = avg_low   (what you'd pay putting in a low buy offer)
--   sell_price = avg_high  (what you'd get putting in a high sell offer)
--   ge_tax     = 2% of the sell price, rounded down, max 5M per item.
--                Old school bonds (13190) are exempt. Other exempt items
--                are cheap ones where 2% rounds to almost nothing anyway.
--   margin     = sell - buy - tax, per item
--   roi_pct    = margin as a percentage of what you paid
--   profit_per_limit = margin x buy limit, the most you could make per
--                4-hour buy limit window
--
-- "Most recent hour" = the latest hour that actually had a price, found
-- with ROW_NUMBER() counting back from the newest hour for each item.
-- Only the last 2 days are searched, which keeps the view fast.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_item_latest AS
SELECT
    i.item_id,
    i.name,
    i.icon,
    i.members,
    i.buy_limit,
    i.high_alch,
    latest.ts                                   AS latest_ts,
    latest.avg_low                              AS buy_price,
    latest.avg_high                             AS sell_price,
    latest.mid,
    CASE WHEN i.item_id = 13190 THEN 0
         ELSE LEAST(FLOOR(latest.avg_high * 0.02), 5000000) END        AS ge_tax,
    latest.avg_high - latest.avg_low
        - CASE WHEN i.item_id = 13190 THEN 0
               ELSE LEAST(FLOOR(latest.avg_high * 0.02), 5000000) END  AS margin,
    (latest.avg_high - latest.avg_low
        - CASE WHEN i.item_id = 13190 THEN 0
               ELSE LEAST(FLOOR(latest.avg_high * 0.02), 5000000) END)
        / NULLIF(latest.avg_low, 0) * 100                              AS roi_pct,
    (latest.avg_high - latest.avg_low
        - CASE WHEN i.item_id = 13190 THEN 0
               ELSE LEAST(FLOOR(latest.avg_high * 0.02), 5000000) END)
        * i.buy_limit                                                  AS profit_per_limit,
    vol.volume_24h,
    vol.gp_traded_24h
FROM items i
JOIN (
    SELECT item_id, ts, avg_high, avg_low, mid,
           ROW_NUMBER() OVER (PARTITION BY item_id ORDER BY ts DESC) AS rn
    FROM v_hourly
    WHERE mid IS NOT NULL
      AND ts >= UTC_TIMESTAMP() - INTERVAL 2 DAY
) latest ON latest.item_id = i.item_id AND latest.rn = 1
LEFT JOIN (
    SELECT item_id,
           SUM(volume)       AS volume_24h,
           SUM(mid * volume) AS gp_traded_24h
    FROM v_hourly
    WHERE ts >= UTC_TIMESTAMP() - INTERVAL 24 HOUR
    GROUP BY item_id
) vol ON vol.item_id = i.item_id
WHERE i.is_tracked = 1;


-- ---------------------------------------------------------------------
-- v_movers : price change over 24 hours and over 7 days
-- ---------------------------------------------------------------------
-- 24h change: average mid of the last 3 finished hours vs the same
-- 3 hours yesterday. Averaging 3 hours instead of comparing single
-- hours smooths out one odd trade making an item look like it moved.
--
-- 7d change: the newest daily row vs the daily row 7 days before it.
-- "Newest" is found from the data (MAX(day)) rather than assumed to be
-- yesterday, so this still works if a rollup is running late.
--
-- AVG(CASE WHEN ... THEN mid END) is "conditional aggregation": it
-- averages only the rows matching the condition, which lets one pass
-- over the data produce both the "now" and "then" numbers.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_movers AS
SELECT
    l.item_id,
    l.name,
    l.icon,
    l.mid,
    l.volume_24h,
    h.mid_now,
    h.mid_24h_ago,
    (h.mid_now / NULLIF(h.mid_24h_ago, 0) - 1) * 100 AS change_24h_pct,
    d.mid_latest_day,
    d.mid_7d_ago,
    (d.mid_latest_day / NULLIF(d.mid_7d_ago, 0) - 1) * 100 AS change_7d_pct
FROM v_item_latest l
LEFT JOIN (
    SELECT item_id,
        AVG(CASE WHEN ts >= UTC_TIMESTAMP() - INTERVAL 4 HOUR THEN mid END) AS mid_now,
        AVG(CASE WHEN ts >= UTC_TIMESTAMP() - INTERVAL 28 HOUR
                  AND ts <  UTC_TIMESTAMP() - INTERVAL 25 HOUR THEN mid END) AS mid_24h_ago
    FROM v_hourly
    WHERE ts >= UTC_TIMESTAMP() - INTERVAL 28 HOUR
    GROUP BY item_id
) h ON h.item_id = l.item_id
LEFT JOIN (
    SELECT v.item_id,
        AVG(CASE WHEN v.day = m.latest_day THEN v.mid END)                    AS mid_latest_day,
        AVG(CASE WHEN v.day = m.latest_day - INTERVAL 7 DAY THEN v.mid END)   AS mid_7d_ago
    FROM v_daily v
    CROSS JOIN (SELECT MAX(day) AS latest_day FROM price_daily) m
    WHERE v.day IN (m.latest_day, m.latest_day - INTERVAL 7 DAY)
    GROUP BY v.item_id
) d ON d.item_id = l.item_id;


-- ---------------------------------------------------------------------
-- v_volatility_30d : how jumpy each item's price is
-- ---------------------------------------------------------------------
-- Step 1 (inside): each day's % change from the day before, using LAG.
-- Step 2 (outside): STDDEV_POP of those daily changes. Standard
-- deviation measures spread: a small number means the price creeps
-- along steadily, a big number means it lurches around.
-- avg_abs_move_pct is the plain-English version: on a typical day,
-- how far does it move either way?
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_volatility_30d AS
SELECT
    r.item_id,
    i.name,
    i.icon,
    COUNT(r.daily_return)             AS days_measured,
    STDDEV_POP(r.daily_return) * 100  AS volatility_pct,
    AVG(ABS(r.daily_return)) * 100    AS avg_abs_move_pct
FROM (
    SELECT item_id, day,
           mid / NULLIF(LAG(mid) OVER (PARTITION BY item_id ORDER BY day), 0) - 1 AS daily_return
    FROM v_daily
    WHERE day >= UTC_DATE() - INTERVAL 31 DAY
) r
JOIN items i ON i.item_id = r.item_id AND i.is_tracked = 1
GROUP BY r.item_id, i.name, i.icon;


-- ---------------------------------------------------------------------
-- v_update_impact : what each game update did to each item's price
-- ---------------------------------------------------------------------
-- For every post with category 'Game Updates', compare each item's
-- average daily mid price:
--   BEFORE = the 2 days before the update day
--   AFTER  = the 2 days after the update day
-- The update day itself is left out, because updates go live part way
-- through the day, so that day is a mix of before and after.
--
-- Rows only appear once both sides have data, so very recent updates
-- show up 2 days later.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_update_impact AS
SELECT
    w.update_id,
    w.title,
    w.update_day,
    w.item_id,
    i.name,
    i.icon,
    w.mid_before,
    w.mid_after,
    (w.mid_after / NULLIF(w.mid_before, 0) - 1) * 100       AS price_change_pct,
    w.volume_before,
    w.volume_after,
    (w.volume_after / NULLIF(w.volume_before, 0) - 1) * 100 AS volume_change_pct
FROM (
    SELECT
        u.update_id,
        u.title,
        DATE(u.published_at) AS update_day,
        d.item_id,
        AVG(CASE WHEN d.day < DATE(u.published_at) THEN d.mid END)    AS mid_before,
        AVG(CASE WHEN d.day > DATE(u.published_at) THEN d.mid END)    AS mid_after,
        SUM(CASE WHEN d.day < DATE(u.published_at) THEN d.volume END) AS volume_before,
        SUM(CASE WHEN d.day > DATE(u.published_at) THEN d.volume END) AS volume_after
    FROM game_updates u
    JOIN v_daily d
      ON d.day BETWEEN DATE(u.published_at) - INTERVAL 2 DAY
                   AND DATE(u.published_at) + INTERVAL 2 DAY
    WHERE u.category = 'Game Updates'
    GROUP BY u.update_id, u.title, DATE(u.published_at), d.item_id
) w
JOIN items i ON i.item_id = w.item_id AND i.is_tracked = 1
WHERE w.mid_before IS NOT NULL
  AND w.mid_after IS NOT NULL;


-- ---------------------------------------------------------------------
-- v_update_top_movers : the 10 biggest movers after each update
-- ---------------------------------------------------------------------
-- ROW_NUMBER() restarts at 1 for each update (PARTITION BY update_id)
-- and counts down from the biggest move. ABS() so big drops rank
-- alongside big rises.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_update_top_movers AS
SELECT *
FROM (
    SELECT
        ui.*,
        ROW_NUMBER() OVER (PARTITION BY ui.update_id
                           ORDER BY ABS(ui.price_change_pct) DESC) AS move_rank
    FROM v_update_impact ui
) ranked
WHERE move_rank <= 10;


-- ---------------------------------------------------------------------
-- v_flags_detail : flags with the item name and update title attached
-- ---------------------------------------------------------------------
-- The flags table stores IDs only (that's normalisation: each fact
-- stored once). This view joins the readable names back on for the
-- dashboard. LEFT JOIN on game_updates because most flags don't have
-- an update linked.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_flags_detail AS
SELECT
    f.flag_id,
    f.ts,
    f.flag_type,
    f.item_id,
    i.name,
    i.icon,
    f.metric_value,
    f.baseline,
    f.score,
    f.update_id,
    u.title        AS update_title,
    u.published_at AS update_published_at
FROM flags f
JOIN items i ON i.item_id = f.item_id
LEFT JOIN game_updates u ON u.update_id = f.update_id;


-- ---------------------------------------------------------------------
-- v_pipeline_health : is the data collection working?
-- ---------------------------------------------------------------------
-- One row per job: when it last ran, whether that run worked, when it
-- last succeeded, and its record over the last 24 hours.
-- SUM(condition) counts the rows where the condition is true, because
-- MySQL treats true as 1 and false as 0.
-- The last_status subquery is "correlated": it runs once per job,
-- using that row's job_name, to find that job's newest run.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_pipeline_health AS
SELECT
    r.job_name,
    MAX(r.started_at) AS last_run_at,
    (SELECT r2.status FROM collector_runs r2
      WHERE r2.job_name = r.job_name
      ORDER BY r2.started_at DESC, r2.run_id DESC LIMIT 1)            AS last_status,
    MAX(CASE WHEN r.status = 'success' THEN r.finished_at END)        AS last_success_at,
    SUM(r.started_at >= UTC_TIMESTAMP() - INTERVAL 24 HOUR)           AS runs_24h,
    SUM(r.started_at >= UTC_TIMESTAMP() - INTERVAL 24 HOUR
        AND r.status = 'failed')                                      AS failures_24h
FROM collector_runs r
GROUP BY r.job_name;


-- =====================================================================
-- PLAYER TRAINING VIEWS (from the Wise Old Man panel)
-- =====================================================================
-- All built on daily_player_gains, which only holds group totals.
-- "This week" = the last 7 days including today (UTC).
-- "Last week" = the 7 days before that.
-- =====================================================================


-- ---------------------------------------------------------------------
-- v_skill_focus_week : which skills the panel trained most
-- ---------------------------------------------------------------------
-- share_pct = this skill's slice of ALL skill XP gained this week.
-- 'overall' is left out, because it's the total of every other skill
-- and would double count.
-- SUM(...) OVER () in the outer query is a window function with an
-- empty window, which means "the total across every row", so each
-- skill can be divided by the grand total without a second query.
-- player_days counts a player once per day they trained the skill, so
-- someone training Slayer on 3 days counts as 3.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_skill_focus_week AS
SELECT
    metric,
    xp_this_week,
    xp_last_week,
    player_days_this_week,
    xp_this_week / NULLIF(SUM(xp_this_week) OVER (), 0) * 100 AS share_pct,
    xp_last_week / NULLIF(SUM(xp_last_week) OVER (), 0) * 100 AS share_last_week_pct
FROM (
    SELECT
        metric,
        COALESCE(SUM(CASE WHEN day >= UTC_DATE() - INTERVAL 6 DAY THEN total_gain END), 0) AS xp_this_week,
        COALESCE(SUM(CASE WHEN day <  UTC_DATE() - INTERVAL 6 DAY THEN total_gain END), 0) AS xp_last_week,
        COALESCE(SUM(CASE WHEN day >= UTC_DATE() - INTERVAL 6 DAY THEN players_gained END), 0) AS player_days_this_week
    FROM daily_player_gains
    WHERE metric_type = 'skill'
      AND metric <> 'overall'
      AND day >= UTC_DATE() - INTERVAL 13 DAY
      -- Mains only. Ironmen train very differently (no Grand Exchange),
      -- so mixing them in would blur both pictures. Each ironman type
      -- has its own rows in v_skill_focus_week_by_band.
      AND rank_band NOT LIKE 'iron%'
    GROUP BY metric
) w;


-- ---------------------------------------------------------------------
-- v_skill_focus_week_by_band : the same, split by rank band
-- ---------------------------------------------------------------------
-- PARTITION BY rank_band makes each group's shares add up to 100% on
-- their own, so you can compare how very experienced and more casual
-- players split their time, and how each ironman type compares.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_skill_focus_week_by_band AS
SELECT
    rank_band,
    metric,
    xp_this_week,
    xp_this_week / NULLIF(SUM(xp_this_week) OVER (PARTITION BY rank_band), 0) * 100 AS share_pct
FROM (
    SELECT
        rank_band,
        metric,
        COALESCE(SUM(total_gain), 0) AS xp_this_week
    FROM daily_player_gains
    WHERE metric_type = 'skill'
      AND metric <> 'overall'
      AND day >= UTC_DATE() - INTERVAL 6 DAY
    GROUP BY rank_band, metric
) w;


-- ---------------------------------------------------------------------
-- v_boss_focus_week : which bosses the panel killed most
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_boss_focus_week AS
SELECT
    metric AS boss,
    COALESCE(SUM(CASE WHEN day >= UTC_DATE() - INTERVAL 6 DAY THEN total_gain END), 0)     AS kills_this_week,
    COALESCE(SUM(CASE WHEN day <  UTC_DATE() - INTERVAL 6 DAY THEN total_gain END), 0)     AS kills_last_week,
    COALESCE(SUM(CASE WHEN day >= UTC_DATE() - INTERVAL 6 DAY THEN players_gained END), 0) AS player_days_this_week
FROM daily_player_gains
WHERE metric_type = 'boss'
  AND day >= UTC_DATE() - INTERVAL 13 DAY
  -- Mains only, for the same reason as v_skill_focus_week.
  AND rank_band NOT LIKE 'iron%'
GROUP BY metric;


-- ---------------------------------------------------------------------
-- v_panel_activity : how much of the panel trained each day
-- ---------------------------------------------------------------------
-- Uses the 'overall' skill: a player gained overall XP if they trained
-- anything at all. active_pct = gained / measured, per day and band.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_panel_activity AS
SELECT
    day,
    rank_band,
    players_measured,
    players_gained AS players_active,
    players_gained / NULLIF(players_measured, 0) * 100 AS active_pct,
    total_gain AS total_xp
FROM daily_player_gains
WHERE metric_type = 'skill'
  AND metric = 'overall';


-- ---------------------------------------------------------------------
-- v_alch_profit : profit from buying an item and casting High Alchemy
-- ---------------------------------------------------------------------
-- High Level Alchemy turns an item into a fixed amount of GP (its
-- high_alch value) and uses up one nature rune per cast. So for each
-- tracked item:
--
--     profit per cast = alch value - what the item costs - a nature rune
--
-- WHICH PRICE COUNTS AS "WHAT IT COSTS"
-- avg_high: the INSTANT-BUY price (v_item_latest calls it sell_price,
-- because a flipper SELLS at that price). Alchers usually buy straight
-- off the GE rather than waiting for a cheap offer to fill, so this is
-- the realistic cost. It also makes the profit a cautious figure: if
-- you do get a cheaper fill, you make more than shown. The nature
-- rune is priced the same way. There's no GE tax to take off, because
-- nothing is sold back on the GE.
--
-- The nature rune price comes from v_item_latest too (item 561), so
-- this view only works while nature runes are a tracked item. They're
-- one of the most traded items in the game, so they always rank in.
-- CROSS JOIN attaches that single price to every item's row.
--
-- profit_per_limit = profit per cast x buy limit: the most you can make
-- from one 4-hour buy limit's worth.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_alch_profit AS
SELECT
    l.item_id,
    l.name,
    l.icon,
    l.members,
    l.buy_limit,
    l.high_alch,
    l.sell_price                                           AS buy_price,
    nat.nature_price,
    l.high_alch - l.sell_price - nat.nature_price          AS profit_per_cast,
    (l.high_alch - l.sell_price - nat.nature_price)
        * l.buy_limit                                      AS profit_per_limit,
    l.volume_24h
FROM v_item_latest l
CROSS JOIN (
    SELECT sell_price AS nature_price
    FROM v_item_latest
    WHERE item_id = 561          -- Nature rune
) nat
WHERE l.high_alch IS NOT NULL
  AND l.sell_price IS NOT NULL;


-- ---------------------------------------------------------------------
-- v_ge_index : one number for the whole market, like a share index
-- ---------------------------------------------------------------------
-- Like the ASX 200 does for shares, this rolls all 312 tracked items
-- into ONE line that shows whether the market as a whole went up or
-- down. It's built in 4 steps (each "WITH" block below is one step,
-- called a CTE, a Common Table Expression: a named mini-query that the
-- next step can read from, so a long query reads top to bottom).
--
-- 1. daily_prices: each item's daily mid price and GP traded, plus the
--    PREVIOUS day's values next to it, using LAG(). LAG() looks back
--    one row within each item's own history (PARTITION BY item_id),
--    in date order.
--
-- 2. item_returns: each item's price change from one day to the next
--    (its "return": 0.02 = up 2%). Two safety rules:
--      - only consecutive days count (a gap in the data isn't a
--        one-day move)
--      - each move is capped at +/-50% ("winsorising"), so one item
--        with a glitched price for a day can't spike the whole index
--
-- 3. daily_change: the market's change each day = the WEIGHTED average
--    of every item's change. Each item's weight is how much GP was
--    traded in it the day before, so a busy market like nature runes
--    moves the index far more than an item barely anyone trades. (The
--    day BEFORE, not the same day, so a sudden trading frenzy can't
--    inflate its own weight.)
--
-- 4. The index itself: each day's change builds on the last, starting
--    from 100. That needs a RUNNING PRODUCT (100 x 1.01 x 0.99 x ...),
--    and SQL only has a running SUM. The maths trick: multiplying
--    numbers is the same as adding their logarithms, then undoing the
--    log with EXP():
--        a x b x c = EXP( LN(a) + LN(b) + LN(c) )
--    So SUM(LN(1 + change)) OVER (ORDER BY day) is a running total of
--    logs, and EXP() of it is the running product.
--
-- 100 = the market's level the day before our data starts, so 112
-- means "12% higher than a year ago" and 95 means "5% lower".
-- price_daily only holds FINISHED days, so today never shows half done.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_ge_index AS
WITH daily_prices AS (
    SELECT
        item_id,
        day,
        mid,
        mid * volume                                                 AS gp_traded,
        LAG(day)          OVER (PARTITION BY item_id ORDER BY day)   AS prev_day,
        LAG(mid)          OVER (PARTITION BY item_id ORDER BY day)   AS prev_mid,
        LAG(mid * volume) OVER (PARTITION BY item_id ORDER BY day)   AS prev_gp_traded
    FROM v_daily
    WHERE mid > 0
),
item_returns AS (
    SELECT
        day,
        item_id,
        LEAST(GREATEST(mid / prev_mid - 1, -0.5), 0.5) AS item_change,
        prev_gp_traded                                  AS weight
    FROM daily_prices
    WHERE prev_day = day - INTERVAL 1 DAY
      AND prev_mid > 0
      AND prev_gp_traded > 0
),
daily_change AS (
    SELECT
        day,
        SUM(item_change * weight) / SUM(weight) AS market_change,
        COUNT(*)                                AS items_counted
    FROM item_returns
    GROUP BY day
)
SELECT
    day,
    market_change * 100                                              AS change_pct,
    items_counted,
    100 * EXP(SUM(LN(1 + market_change)) OVER (ORDER BY day
              ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW))      AS index_value
FROM daily_change;
