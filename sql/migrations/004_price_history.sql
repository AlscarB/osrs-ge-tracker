-- =====================================================================
-- Migration 004: tables for price history back to 2015
-- =====================================================================
-- Run by:  python -m tracker.migrate   (it runs each migration only once)
--
-- Adds two new, empty tables (see TABLES 13 and 14 in sql/schema.sql):
--   price_history     each item's daily GE guide price since 2015
--   ge_index_history  the saved long-run GE index worked out from it
-- Fill them with:
--   python -m tracker.backfill_history       (about 5 to 10 minutes)
--   python -m tracker.refresh_index_history
--
-- Brand-new tables, so nothing existing is touched, and IF NOT EXISTS
-- makes this safe to run again.
-- =====================================================================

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
