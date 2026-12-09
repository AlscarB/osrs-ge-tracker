-- =====================================================================
-- Migration 001: add the ironman groups to the player panel
-- =====================================================================
-- Run by:  python -m tracker.migrate   (it runs each migration only once)
--
-- WHAT IT CHANGES
-- The rank_band column only allowed the 4 regular-account bands. The
-- panel now also samples three ironman types, so both tables that store
-- rank_band need 3 new allowed values:
--     iron_standard, iron_hardcore, iron_ultimate
--
-- WHY TWO DIFFERENT METHODS
-- 1. tracked_players: rank_band is an ordinary column there, so it can
--    simply be changed in place with ALTER TABLE ... MODIFY COLUMN.
-- 2. daily_player_gains: rank_band is part of the PRIMARY KEY. TiDB
--    only allows the most minimal changes to primary key columns, and
--    its documentation doesn't say whether adding ENUM values counts.
--    Rather than risk a half-applied change on the live database, this
--    uses the standard COPY AND SWAP pattern:
--      a. create a new table with the new allowed values
--      b. copy every row across
--      c. swap the names, so the new table takes over
--      d. drop the old copy
--    The primary key is never altered, so this works on any MySQL-style
--    database. Views find tables by name, so they pick up the new table
--    straight away (setup_db.py re-creates them afterwards anyway).
--
-- The daily panel job runs overnight. Run this during the day so it
-- can't overlap with the job writing to daily_player_gains.
-- =====================================================================


-- 1. tracked_players: change the column in place
ALTER TABLE tracked_players
    MODIFY COLUMN rank_band ENUM('top_10k', '10k_100k', '100k_500k', '500k_plus',
                                 'iron_standard', 'iron_hardcore', 'iron_ultimate') NOT NULL;


-- 2a. A clean new table (dropped first in case an earlier attempt was
--     interrupted part way and left one behind)
DROP TABLE IF EXISTS daily_player_gains_new;

CREATE TABLE daily_player_gains_new (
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


-- 2b. Copy every row. CAST(... AS CHAR) passes each band by its NAME
--     ('top_10k'), because inside MySQL an ENUM is stored as a position
--     number, and position numbers only match if both lists are in the
--     same order. Copying by name is correct no matter what.
INSERT INTO daily_player_gains_new
    (day, rank_band, metric, metric_type, players_measured, players_gained, total_gain)
SELECT day, CAST(rank_band AS CHAR), metric, CAST(metric_type AS CHAR),
       players_measured, players_gained, total_gain
FROM daily_player_gains;


-- 2c. Swap: the old table steps aside, the new one takes its name.
RENAME TABLE daily_player_gains TO daily_player_gains_old;
RENAME TABLE daily_player_gains_new TO daily_player_gains;


-- 2d. The old copy is no longer needed.
DROP TABLE daily_player_gains_old;
