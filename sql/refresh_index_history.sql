-- =====================================================================
-- refresh_index_history.sql
-- =====================================================================
-- Replaces the saved long-run index in ge_index_history with the
-- latest answer from v_ge_index_history. Run weekly by
-- tracker/refresh_index_history.py, after the price history top-up.
--
-- Both statements run inside ONE transaction (see the script), so the
-- dashboard keeps seeing the old rows until the new ones are all in,
-- and a failure part way changes nothing.
-- =====================================================================

DELETE FROM ge_index_history;

INSERT INTO ge_index_history (day, index_value, change_pct, items_counted, refreshed_at)
SELECT day, index_value, change_pct, items_counted, UTC_TIMESTAMP()
FROM v_ge_index_history;
