-- =====================================================================
-- osrs-ge-tracker : database schema
-- =====================================================================
-- This file creates the database and all 7 tables for the project.
--
-- It is SAFE TO RE-RUN. Every statement uses "IF NOT EXISTS", so running
-- it a second time will not delete or change any data that is already
-- stored. That matters because the collector will be filling these
-- tables every hour, and we never want a setup script to wipe history.
--
-- Written for TiDB Cloud Starter, which speaks MySQL. Everything here
-- is plain MySQL 8 syntax, so it also runs on a local MySQL install.
--
-- A few design rules used all the way through:
--
--   1. ALL TIMES ARE STORED IN UTC (Coordinated Universal Time).
--      The prices API gives times as Unix timestamps, which are UTC.
--      Melbourne changes its clocks for daylight saving, so storing
--      local time would create duplicate or missing hours twice a
--      year. We convert to Melbourne time only when displaying data.
--
--   2. DATETIME, NOT TIMESTAMP, for time columns.
--      MySQL's TIMESTAMP type silently converts values using the
--      session's time zone and stops working in the year 2038.
--      DATETIME stores exactly what we give it.
--
--   3. BIG NUMBERS FOR PRICES.
--      The wiki docs warn prices can be bigger than a 32-bit INT
--      (max about 2.1 billion) and that averages can have decimals.
--      So averages use DECIMAL(16,2) and volumes use BIGINT.
--
--   4. NO SEMICOLONS INSIDE COMMENTS.
--      The setup script splits this file into separate statements at
--      each semicolon, so comments must never contain one.
-- =====================================================================


-- ---------------------------------------------------------------------
-- The database itself.
-- utf8mb4 is MySQL's "full" Unicode character set. Plain "utf8" in
-- MySQL is an old, cut-down version that cannot store some characters,
-- so utf8mb4 is the safe default.
-- ---------------------------------------------------------------------
CREATE DATABASE IF NOT EXISTS osrs_tracker
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_general_ci;

USE osrs_tracker;


-- ---------------------------------------------------------------------
-- TABLE 1: items
-- One row per tradeable item, filled from the API's /mapping endpoint.
-- This is the "parent" table. Price and flag rows point back to it.
--
-- is_tracked decides which items get hourly price snapshots.
-- We track roughly the top 300 by GP traded, plus any you add by hand.
-- tracked_reason records WHY an item is tracked, so a re-ranking job
-- can refresh the top 300 without un-tracking your manual picks.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS items (
    -- Item IDs come from the game itself, so we do NOT auto-increment.
    item_id         INT UNSIGNED    NOT NULL,
    name            VARCHAR(100)    NOT NULL,
    -- 1000, not 255: an item added in Dec 2026 had a longer examine
    -- text and broke the daily refresh (see sql/migrations/003).
    examine         VARCHAR(1000)   NULL,
    members         BOOLEAN         NOT NULL DEFAULT 0,
    -- Some items have no buy limit or alch value in the mapping,
    -- so these columns are allowed to be NULL (empty).
    buy_limit       INT UNSIGNED    NULL,
    value           INT UNSIGNED    NULL,
    low_alch        INT UNSIGNED    NULL,
    high_alch       INT UNSIGNED    NULL,
    icon            VARCHAR(100)    NULL,
    is_tracked      BOOLEAN         NOT NULL DEFAULT 0,
    tracked_reason  ENUM('top_volume', 'manual') NULL,
    -- DEFAULT CURRENT_TIMESTAMP fills these in automatically.
    -- Our connection code sets the session time zone to UTC first,
    -- so these automatic times are UTC as well.
    first_seen      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_updated    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
                                    ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (item_id),
    -- Index so "show me all tracked items" does not scan every row.
    INDEX idx_items_tracked (is_tracked),
    -- Index so searching items by name in the dashboard is quick.
    INDEX idx_items_name (name)
);


-- ---------------------------------------------------------------------
-- TABLE 2: price_hourly
-- One row per tracked item per hour, from the API's /1h endpoint.
-- This is the biggest table, roughly 7,200 new rows a day.
--
-- COMPOSITE PRIMARY KEY (item_id, ts):
-- An item can only have ONE row for a given hour. If the collector
-- accidentally runs twice in the same hour, the second insert hits
-- this key instead of creating a duplicate. The collector will use
-- "INSERT ... ON DUPLICATE KEY UPDATE" so a re-run just refreshes
-- the row. This "safe to run twice" idea is called idempotency.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS price_hourly (
    item_id     INT UNSIGNED     NOT NULL,
    -- Start of the hour this average covers, in UTC.
    ts          DATETIME         NOT NULL,
    -- Average instant-buy price (the "high") and instant-sell
    -- price (the "low") for that hour. NULL if nobody traded
    -- that side of the item during the hour.
    avg_high    DECIMAL(16,2)    NULL,
    avg_low     DECIMAL(16,2)    NULL,
    -- How many were traded at the high and low prices.
    high_vol    BIGINT UNSIGNED  NOT NULL DEFAULT 0,
    low_vol     BIGINT UNSIGNED  NOT NULL DEFAULT 0,

    PRIMARY KEY (item_id, ts),
    -- The primary key already makes "one item over time" fast.
    -- This extra index makes "all items at one time" fast too,
    -- which the top risers/fallers queries need.
    INDEX idx_hourly_ts (ts),
    CONSTRAINT fk_hourly_item
        FOREIGN KEY (item_id) REFERENCES items (item_id)
);


-- ---------------------------------------------------------------------
-- TABLE 3: price_daily
-- One row per item per day. Two sources feed this table:
--   backfill = the one-off /timeseries?lookback=1y pull, which gives
--              about a year of daily history straight away
--   rollup   = later, we summarise each finished day of price_hourly
--              into a single daily row
-- Keeping daily data in its own table keeps long-range charts fast,
-- because they read 365 rows per item instead of 8,760.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS price_daily (
    item_id     INT UNSIGNED     NOT NULL,
    day         DATE             NOT NULL,
    avg_high    DECIMAL(16,2)    NULL,
    avg_low     DECIMAL(16,2)    NULL,
    high_vol    BIGINT UNSIGNED  NOT NULL DEFAULT 0,
    low_vol     BIGINT UNSIGNED  NOT NULL DEFAULT 0,
    source      ENUM('backfill', 'rollup') NOT NULL,

    PRIMARY KEY (item_id, day),
    INDEX idx_daily_day (day),
    CONSTRAINT fk_daily_item
        FOREIGN KEY (item_id) REFERENCES items (item_id)
);


-- ---------------------------------------------------------------------
-- TABLE 4: player_counts
-- Total players online, captured each hour.
-- The key is (ts, source) rather than just ts, so that if we later add
-- Steam player counts they can sit alongside the official world list
-- numbers for the same hour without clashing.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS player_counts (
    ts              DATETIME            NOT NULL,
    source          VARCHAR(30)         NOT NULL DEFAULT 'world_list',
    total_players   INT UNSIGNED        NOT NULL,
    -- How many worlds were added up. A sudden drop here usually means
    -- the source changed or failed, not that players vanished, so it
    -- is a handy sanity check.
    worlds_counted  SMALLINT UNSIGNED   NULL,

    PRIMARY KEY (ts, source)
);


-- ---------------------------------------------------------------------
-- TABLE 5: game_updates
-- News posts and patch dates, used to line price moves up with updates.
--
-- Here we DO auto-increment the ID, because news posts do not come with
-- a neat numeric ID of their own. The URL is UNIQUE instead, so the
-- same post can never be saved twice even if the feed repeats it.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS game_updates (
    update_id       INT UNSIGNED    NOT NULL AUTO_INCREMENT,
    title           VARCHAR(255)    NOT NULL,
    published_at    DATETIME        NOT NULL,
    url             VARCHAR(500)    NOT NULL,
    -- e.g. "Game Updates", "Community", "Future Updates".
    category        VARCHAR(50)     NULL,
    source          ENUM('news_feed', 'backfill') NOT NULL,
    added_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (update_id),
    UNIQUE KEY uq_updates_url (url),
    -- "Which update happened closest to this date?" needs this index.
    INDEX idx_updates_published (published_at)
);


-- ---------------------------------------------------------------------
-- TABLE 6: flags
-- Unusual market moves that our SQL analysis detects, e.g. an hour
-- where volume was far above an item's normal level.
--
-- update_id links a flag to the game update it lines up with, if any.
-- It is NULLABLE because many flags will not match any update.
-- ON DELETE SET NULL means: if an update row is ever deleted, the flag
-- stays but loses its link, instead of blocking the delete.
--
-- The UNIQUE key stops the same flag being recorded twice when the
-- detection query is re-run over the same time period.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS flags (
    flag_id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    item_id         INT UNSIGNED    NOT NULL,
    ts              DATETIME        NOT NULL,
    flag_type       ENUM('volume_spike', 'price_jump', 'price_drop') NOT NULL,
    -- What we saw, what "normal" looked like, and how far apart they
    -- are. For volume spikes, score will be a z-score, meaning how
    -- many standard deviations above the item's normal level it was.
    -- For price moves, score will be the percentage change.
    metric_value    DECIMAL(20,2)   NOT NULL,
    baseline        DECIMAL(20,2)   NULL,
    score           DECIMAL(10,2)   NULL,
    update_id       INT UNSIGNED    NULL,
    created_at      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (flag_id),
    UNIQUE KEY uq_flags_item_ts_type (item_id, ts, flag_type),
    INDEX idx_flags_ts (ts),
    CONSTRAINT fk_flags_item
        FOREIGN KEY (item_id) REFERENCES items (item_id),
    CONSTRAINT fk_flags_update
        FOREIGN KEY (update_id) REFERENCES game_updates (update_id)
        ON DELETE SET NULL
);


-- ---------------------------------------------------------------------
-- TABLE 7: collector_runs
-- A log row for every time a collector job runs.
-- The job writes a 'running' row when it starts, then updates it to
-- 'success' or 'failed' when it finishes. A row stuck on 'running'
-- means the job crashed hard or was killed part way through.
-- This lets the dashboard show pipeline health: last successful run,
-- failure rate, rows written per run.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS collector_runs (
    run_id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    -- e.g. 'prices_hourly', 'mapping', 'player_counts', 'news'.
    job_name        VARCHAR(50)     NOT NULL,
    started_at      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at     DATETIME        NULL,
    status          ENUM('running', 'success', 'failed') NOT NULL DEFAULT 'running',
    rows_written    INT UNSIGNED    NOT NULL DEFAULT 0,
    error_message   TEXT            NULL,

    PRIMARY KEY (run_id),
    -- "Latest run of each job" is the most common question here.
    INDEX idx_runs_job_started (job_name, started_at)
);


-- =====================================================================
-- PLAYER TRAINING DATA (added later, from Wise Old Man)
-- =====================================================================
-- A fixed PANEL of about 1,000 players, sampled from Wise Old Man's
-- leaderboard, whose stats we read once a day to see what the player
-- base is training. The dashboard only ever shows GROUP TOTALS, never
-- individual players.
-- =====================================================================


-- ---------------------------------------------------------------------
-- TABLE 8: tracked_players
-- The panel. One row per sampled player.
--
-- wom_id is Wise Old Man's permanent ID for the player. We look players
-- up by this number rather than by name, so a name change can't break
-- the panel.
--
-- rank_band records which GROUP the player was sampled into:
--   top_10k / 10k_100k / 100k_500k / 500k_plus = regular ("main")
--     accounts, by where they sat on the hours-played leaderboard
--   iron_standard / iron_hardcore / iron_ultimate = ironman accounts
--     of each type, sampled across that type's whole leaderboard
-- so the dashboard can compare experienced vs casual players, and mains
-- vs ironmen. (The ironman values were added later by
-- sql/migrations/001_iron_groups.sql on the live database.)
--
-- active / fail_count: if a player can't be found 3 days in a row
-- (archived, banned, removed), they're switched off instead of being
-- retried forever.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tracked_players (
    player_id         INT UNSIGNED     NOT NULL AUTO_INCREMENT,
    wom_id            INT UNSIGNED     NOT NULL,
    username          VARCHAR(20)      NOT NULL,
    rank_band         ENUM('top_10k', '10k_100k', '100k_500k', '500k_plus',
                           'iron_standard', 'iron_hardcore', 'iron_ultimate') NOT NULL,
    ehp_rank_at_pick  INT UNSIGNED     NULL,
    added_at          DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP,
    active            BOOLEAN          NOT NULL DEFAULT 1,
    fail_count        TINYINT UNSIGNED NOT NULL DEFAULT 0,
    last_checked_at   DATETIME         NULL,
    last_snapshot_at  DATETIME         NULL,

    PRIMARY KEY (player_id),
    UNIQUE KEY uq_players_wom_id (wom_id),
    INDEX idx_players_band (rank_band, active)
);


-- ---------------------------------------------------------------------
-- TABLE 9: player_snapshots
-- Raw stats for each panel player, each time Wise Old Man has a NEW
-- snapshot for them. Kept for 14 days only (a cleanup job in batch B
-- deletes older rows), because keeping every value forever would fill
-- the free database. The permanent record is the daily summary table
-- that batch B adds.
--
-- "LONG" FORMAT: one row per player, per snapshot, per metric, instead
-- of one wide row with 114 columns. Long format means a new skill or
-- boss added to the game needs NO schema change, it's just a new
-- metric name. (That's exactly what happened with Sailing.)
--
-- value = experience for skills, kill count for bosses, score for
-- activities (like clue scrolls), and the number for computed metrics
-- (ehp = efficient hours played, ehb = efficient hours bossed).
-- Unranked values (-1 from the API) are NOT stored, so they can never
-- be mistaken for real numbers.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS player_snapshots (
    player_id     INT UNSIGNED  NOT NULL,
    snapshot_at   DATETIME      NOT NULL,
    metric        VARCHAR(40)   NOT NULL,
    metric_type   ENUM('skill', 'boss', 'activity', 'computed') NOT NULL,
    value         DECIMAL(16,2) NOT NULL,

    PRIMARY KEY (player_id, snapshot_at, metric),
    INDEX idx_snapshots_time (snapshot_at),
    CONSTRAINT fk_snapshots_player
        FOREIGN KEY (player_id) REFERENCES tracked_players (player_id)
);


-- ---------------------------------------------------------------------
-- TABLE 10: daily_player_gains
-- The PERMANENT summary of what the panel trained, built from
-- player_snapshots by sql/summarise_panel.sql. Raw snapshots are only
-- kept for 14 days, so this table is the long-term record.
--
-- One row per day, rank band and metric (skill, boss, activity or
-- computed). Only GROUP totals are stored here, never individual
-- players.
--
--   players_measured = panel players who had a gain worked out that day
--                      (including gains of zero)
--   players_gained   = how many of them gained more than zero
--   total_gain       = everything they gained added together
--                      (XP for skills, kills for bosses)
--
-- A gain is dated to the day of the LATER snapshot. If a player's two
-- snapshots are several days apart, the whole gain lands on the later
-- day, which is why the dashboard shows weekly totals rather than
-- daily ones.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS daily_player_gains (
    day               DATE            NOT NULL,
    rank_band         ENUM('top_10k', '10k_100k', '100k_500k', '500k_plus',
                           'iron_standard', 'iron_hardcore', 'iron_ultimate') NOT NULL,
    metric            VARCHAR(40)     NOT NULL,
    metric_type       ENUM('skill', 'boss', 'activity', 'computed') NOT NULL,
    players_measured  INT UNSIGNED    NOT NULL,
    players_gained    INT UNSIGNED    NOT NULL,
    total_gain        DECIMAL(20,2)   NOT NULL,

    PRIMARY KEY (day, rank_band, metric),
    INDEX idx_gains_metric (metric_type, metric, day)
);


-- ---------------------------------------------------------------------
-- TABLE 11: schema_migrations
-- A record of which migration files (sql/migrations/) have been run on
-- this database, so tracker/migrate.py runs each one exactly once.
--
-- WHAT A MIGRATION IS
-- schema.sql describes the database as it should look for a FRESH
-- install. But the live database already exists and is full of data,
-- and "CREATE TABLE IF NOT EXISTS" never changes a table that's already
-- there. A migration is a small, numbered SQL file that changes the
-- LIVE database from one version to the next (adding a column, a new
-- allowed value, and so on). Teams keep them in order so every copy of
-- the database goes through exactly the same steps.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename    VARCHAR(100) NOT NULL,
    applied_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (filename)
);


-- ---------------------------------------------------------------------
-- TABLE 12: update_top_movers
-- A SAVED COPY of the view v_update_top_movers (the 10 items that moved
-- most around each game update), refreshed every hour by
-- tracker/refresh_update_movers.py.
--
-- WHY A TABLE AND NOT JUST THE VIEW
-- A view is a saved QUESTION: the database works the answer out again
-- every time it's asked. This one compares every item's price before
-- and after every update for a whole year, which took about 6.5
-- seconds, every time someone opened the Updates page. The answer only
-- changes when new daily prices arrive, so the hourly job now works it
-- out once and saves it here. Saving a view's answer like this is
-- called "materialising" the view. The view stays as the one place the
-- logic is written, and this table is just its latest answer.
-- refreshed_at records when that answer was saved.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS update_top_movers (
    update_id          INT UNSIGNED     NOT NULL,
    title              VARCHAR(255)     NOT NULL,
    update_day         DATE             NOT NULL,
    item_id            INT UNSIGNED     NOT NULL,
    name               VARCHAR(100)     NOT NULL,
    icon               VARCHAR(100)     NULL,
    mid_before         DOUBLE           NULL,
    mid_after          DOUBLE           NULL,
    price_change_pct   DOUBLE           NULL,
    volume_before      BIGINT           NULL,
    volume_after       BIGINT           NULL,
    volume_change_pct  DOUBLE           NULL,
    move_rank          INT UNSIGNED     NOT NULL,
    refreshed_at       DATETIME         NOT NULL,

    PRIMARY KEY (update_id, item_id),
    -- The Updates page lists one update's movers in rank order.
    INDEX idx_movers_rank (update_id, move_rank)
);


-- ---------------------------------------------------------------------
-- TABLE 13: price_history
-- Each tracked item's official GE GUIDE PRICE and trading volume for
-- every day back to 2015, from the Weird Gloop API (the OSRS Wiki's data
-- partner). Filled once by tracker/backfill_history.py, then topped up
-- weekly.
--
-- WHY A SEPARATE TABLE FROM price_daily
-- The guide price is Jagex's official once-a-day price. It's smoothed
-- and lags the real market, so it's a DIFFERENT measure from the
-- real-time prices in price_daily. Mixing the two in one table would
-- put a fake jump in every chart where one source hands over to the
-- other. volume is NULL before about Sept 2018, when Jagex's volume
-- data starts.
--
-- TABLE 14: ge_index_history
-- A SAVED copy of v_ge_index_history: the GE index worked out from
-- price_history back to 2015. That's about 1.2 million rows of window
-- functions, far too slow to work out on every page visit, so the
-- weekly job saves the answer here (same idea as update_top_movers).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS price_history (
    item_id     INT UNSIGNED     NOT NULL,
    day         DATE             NOT NULL,
    price       BIGINT UNSIGNED  NOT NULL,
    volume      BIGINT UNSIGNED  NULL,

    PRIMARY KEY (item_id, day)
);

CREATE TABLE IF NOT EXISTS ge_index_history (
    day             DATE          NOT NULL,
    index_value     DOUBLE        NOT NULL,
    change_pct      DOUBLE        NOT NULL,
    items_counted   INT UNSIGNED  NOT NULL,
    refreshed_at    DATETIME      NOT NULL,

    PRIMARY KEY (day)
);
