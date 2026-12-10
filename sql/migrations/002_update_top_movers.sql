-- =====================================================================
-- Migration 002: a saved table for the Updates page's movers
-- =====================================================================
-- Run by:  python -m tracker.migrate   (it runs each migration only once)
--
-- Adds update_top_movers, a saved copy of the slow view
-- v_update_top_movers (see the notes on TABLE 12 in sql/schema.sql).
-- It starts empty. Fill it straight away with:
--     python -m tracker.refresh_update_movers
-- after which the hourly job keeps it up to date.
--
-- A brand-new table, so nothing existing is touched, and IF NOT EXISTS
-- makes it safe to run again.
-- =====================================================================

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
