-- =====================================================================
-- refresh_update_movers.sql
-- =====================================================================
-- Replaces the saved copy in update_top_movers with the view's latest
-- answer. Run hourly by tracker/refresh_update_movers.py.
--
-- WHY IT'S SAFE TO CLEAR AND REFILL
-- tracker/refresh_update_movers.py runs both statements inside ONE
-- transaction and only commits at the end. A transaction is a group of
-- changes the database treats as a single step: other connections (the
-- dashboard) keep seeing the OLD rows until the commit, then see all
-- the NEW rows at once. Nobody ever sees a half-empty table, and if the
-- refill fails part way, nothing changes at all.
--
-- (The slow part, working out the view, happens inside the INSERT. It
-- now costs the hourly job a few seconds instead of costing every
-- dashboard visitor.)
-- =====================================================================

DELETE FROM update_top_movers;

INSERT INTO update_top_movers
    (update_id, title, update_day, item_id, name, icon,
     mid_before, mid_after, price_change_pct,
     volume_before, volume_after, volume_change_pct,
     move_rank, refreshed_at)
SELECT
    update_id, title, update_day, item_id, name, icon,
    mid_before, mid_after, price_change_pct,
    volume_before, volume_after, volume_change_pct,
    move_rank, UTC_TIMESTAMP()
FROM v_update_top_movers;
