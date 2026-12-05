-- =====================================================================
-- track_test_items.sql
-- =====================================================================
-- TEMPORARY: marks a handful of well-known items as tracked, so you
-- can test collect_prices.py before batch 3 picks the real top 300.
--
-- Run it in MySQL Workbench (connected to TiDB) AFTER running
-- collect_mapping.py, because the items need to exist first.
--
-- Matching by name instead of item ID means there's no risk of a
-- typo'd ID silently tracking the wrong item.
-- tracked_reason = 'manual' so the batch 3 ranking script knows these
-- were hand-picked and leaves them alone.
-- =====================================================================

USE osrs_tracker;

UPDATE items
SET is_tracked = 1,
    tracked_reason = 'manual'
WHERE name IN (
    'Twisted bow',
    'Abyssal whip',
    'Dragon bones',
    'Nature rune',
    'Cannonball',
    'Shark',
    'Zulrah''s scales',
    'Old school bond'
);
-- Note: the two apostrophes in Zulrah''s are how SQL writes ONE
-- apostrophe inside a text value.

-- Check it worked. You should see 8 rows.
SELECT item_id, name, buy_limit, is_tracked, tracked_reason
FROM items
WHERE is_tracked = 1
ORDER BY name;
