"""
Pipeline page: is the data collection healthy?

This is the "behind the scenes" page. It shows that the project is a
working, monitored pipeline rather than a one-off data dump:
  - every job's last run, last success and 24-hour record
  - how fresh each table's data is
  - the most recent failures with their error messages
"""

import pandas as pd
import streamlit as st

from data_access import prefetch
from osrs_style import to_melbourne

st.title("Pipeline health")
st.caption("Collectors run on GitHub Actions, started hourly by an outside timer "
           "(cron-job.org): prices, player counts, the daily rollup, flag detection and the "
           "saved update movers every hour, and the item list and news feed daily.")

# All three queries start at once (see data_access.prefetch).
q = prefetch(
    health="SELECT * FROM v_pipeline_health ORDER BY job_name",
    fresh="""
        SELECT 'Hourly prices' AS data, MAX(ts) AS latest, COUNT(*) AS row_count FROM price_hourly
        UNION ALL SELECT 'Daily prices', MAX(day), COUNT(*) FROM price_daily
        UNION ALL SELECT 'Player counts', MAX(ts), COUNT(*) FROM player_counts
        UNION ALL SELECT 'Game updates', MAX(published_at), COUNT(*) FROM game_updates
        UNION ALL SELECT 'Flags', MAX(created_at), COUNT(*) FROM flags
        UNION ALL SELECT 'Update movers (saved)', MAX(refreshed_at), COUNT(*)
                  FROM update_top_movers
    """,
    failures="SELECT job_name, started_at, RIGHT(error_message, 300) AS error "
             "FROM collector_runs WHERE status = 'failed' ORDER BY started_at DESC LIMIT 10",
)

# ---------------------------------------------------------------------
# Job status
# ---------------------------------------------------------------------
with st.spinner("Loading job status..."):
    health = q["health"].result()
if health.empty:
    st.info("No runs logged yet.")
    st.stop()

health["status"] = health["last_status"].map(
    {"success": "OK", "failed": "FAILED", "running": "Running"}).fillna("-")
for col in ("last_run_at", "last_success_at"):
    health[col] = to_melbourne(health[col]).dt.strftime("%d %b %I:%M%p").fillna("-")

st.dataframe(
    health[["job_name", "status", "last_run_at", "last_success_at", "runs_24h", "failures_24h"]],
    column_config={
        "job_name": "Job", "status": "Last run",
        "last_run_at": "Last ran", "last_success_at": "Last succeeded",
        "runs_24h": st.column_config.NumberColumn("Runs (24h)", format="%d"),
        "failures_24h": st.column_config.NumberColumn("Failures (24h)", format="%d"),
    },
    hide_index=True, width="stretch",
)

# ---------------------------------------------------------------------
# Data freshness
# ---------------------------------------------------------------------
st.subheader("Data freshness")
with st.spinner("Loading data freshness..."):
    fresh = q["fresh"].result()
# Show times in Melbourne time, EXCEPT daily prices: those are calendar
# dates, and converting a date as if it were midnight UTC would wrongly
# show it as 11am.
is_daily = fresh["data"] == "Daily prices"
times = to_melbourne(fresh["latest"]).dt.strftime("%d %b %Y %I:%M%p")
fresh["latest"] = times.where(~is_daily, pd.to_datetime(fresh["latest"]).dt.strftime("%d %b %Y"))
st.dataframe(fresh, column_config={
    "data": "Data", "latest": "Newest entry",
    "row_count": st.column_config.NumberColumn("Rows", format="localized"),
}, hide_index=True, width="stretch")

# ---------------------------------------------------------------------
# Recent failures
# ---------------------------------------------------------------------
st.subheader("Recent failures")
with st.spinner("Loading failures..."):
    failures = q["failures"].result()
if failures.empty:
    st.success("No failures logged.")
else:
    failures["started_at"] = to_melbourne(failures["started_at"]).dt.strftime("%d %b %I:%M%p")
    st.dataframe(failures, column_config={
        "job_name": "Job", "started_at": "When", "error": "Error (last part)",
    }, hide_index=True, width="stretch")
