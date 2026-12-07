"""
Training page: what is the player base training and killing?

Data comes from the Wise Old Man panel (about 1,000 players sampled
across 4 rank bands). Only GROUP totals are shown, never individuals.

SECTIONS
  1. headline stats
  2. combat vs non-combat split, then a table for each
  3. popular bosses (sorted by how many players, not total kills)
  4. heatmap: how each rank band splits its XP across skills
  5. daily activity: share of each band that trained each day

WHY THIS PAGE DOES ITS MATHS IN PANDAS
--------------------------------------
Every filter combination (band, hide Hitpoints, share vs players)
would need its own SQL view. Instead the page loads the last 14 days
of daily_player_gains in ONE cached query (only a few thousand rows of
group totals) and slices it in pandas. The SQL views in views.sql do
the same maths and stay as the SQL showcase.

"PLAYER-DAYS"
-------------
daily_player_gains counts players per day, so a week's "players" is
really player-days: one person training Slayer on 3 days counts as 3.
That's still the right measure of popularity, and the page labels it
honestly.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data_access import query
from osrs_style import BG, GREEN, MUTED, ORANGE, YELLOW, format_gp, icon_url

st.title("Player training")
st.caption(
    "Based on a panel of about 1,000 players tracked on Wise Old Man, sampled across 4 rank "
    "bands by hours played. WOM players tend to be more engaged than average, so treat this as "
    "a view of active players, not everyone. Only group totals are shown. Weeks run in UTC."
)

# ---------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------
# The 7 skills that count towards combat level (the game's own definition).
COMBAT_SKILLS = {"attack", "strength", "defence", "hitpoints", "ranged", "prayer", "magic"}

BAND_LABELS = {"top_10k": "Top 10k", "10k_100k": "10k to 100k",
               "100k_500k": "100k to 500k", "500k_plus": "500k+"}

# WOM metric names that don't title-case into the in-game name.
NAME_FIXES = {"runecrafting": "Runecraft"}


def nice_name(metric: str) -> str:
    """'the_fractured_archive' -> 'The Fractured Archive'."""
    return NAME_FIXES.get(metric, metric.replace("_", " ").title())


def skill_icon(metric: str) -> str | None:
    """Wiki skill icons are named like 'Strength icon.png'."""
    return icon_url(f"{nice_name(metric)} icon.png")


# ---------------------------------------------------------------------
# Data: one query for the last 14 days of group totals
# ---------------------------------------------------------------------
gains = query(
    "SELECT day, rank_band, metric, metric_type, players_measured, players_gained, total_gain "
    "FROM daily_player_gains WHERE day >= UTC_DATE() - INTERVAL 13 DAY"
)
panel = query("SELECT COUNT(*) AS n FROM tracked_players WHERE active = 1")

if gains.empty:
    st.info("No training data yet. It appears after each panel player has two snapshots.")
    st.stop()

gains["day"] = pd.to_datetime(gains["day"])
today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
gains["week"] = (gains["day"] >= today - pd.Timedelta(days=6)).map({True: "this", False: "last"})

# ---------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------
c1, c2, c3 = st.columns([2, 2, 2])
band_choice = c1.selectbox("Players", ["All bands"] + list(BAND_LABELS.values()))
measure = c2.radio("Measure", ["Share of XP", "Players"], horizontal=True,
                   help="Share of XP: how much was trained. Players: how many player-days "
                        "trained it, so one big grinder can't dominate.")
hide_hp = c3.checkbox("Hide Hitpoints", value=True,
                      help="Hitpoints XP comes automatically with every combat hit, "
                           "so it double counts combat training.")

data = gains
if band_choice != "All bands":
    band_key = {v: k for k, v in BAND_LABELS.items()}[band_choice]
    data = gains[gains["rank_band"] == band_key]

# ---------------------------------------------------------------------
# Headline stats
# ---------------------------------------------------------------------
skills = data[(data["metric_type"] == "skill") & (data["metric"] != "overall")]
if hide_hp:
    skills = skills[skills["metric"] != "hitpoints"]
this_week = skills[skills["week"] == "this"]

overall = data[(data["metric"] == "overall") & (data["metric_type"] == "skill")]
# Latest day that has data. Its active share = gained / measured.
latest_day = overall["day"].max()
latest = overall[overall["day"] == latest_day]
active_pct = (latest["players_gained"].sum() / latest["players_measured"].sum() * 100
              if not latest.empty and latest["players_measured"].sum() else None)
boss_kills = data[(data["metric_type"] == "boss") & (data["week"] == "this")]["total_gain"].sum()

m1, m2, m3, m4 = st.columns(4)
m1.metric("Panel players", f"{int(panel.iloc[0]['n']):,}")
m2.metric("Trained on latest day", f"{active_pct:.0f}%" if active_pct is not None else "-",
          help=f"Share of measured players who gained any XP on {latest_day:%d %b}."
          if pd.notna(latest_day) else None)
m3.metric("XP gained this week", format_gp(this_week["total_gain"].sum()))
m4.metric("Boss kills this week", f"{int(boss_kills):,}")

# ---------------------------------------------------------------------
# Combat vs non-combat
# ---------------------------------------------------------------------
st.subheader("Combat vs non-combat")
by_skill = (skills.groupby(["metric", "week"])
            .agg(xp=("total_gain", "sum"), players=("players_gained", "sum"))
            .unstack("week", fill_value=0))
# Flatten the two-level column names, e.g. ("xp", "this") -> "xp_this".
by_skill.columns = [f"{a}_{b}" for a, b in by_skill.columns]
for col in ("xp_this", "xp_last", "players_this", "players_last"):
    if col not in by_skill.columns:
        by_skill[col] = 0
by_skill = by_skill.reset_index()
by_skill["group"] = by_skill["metric"].map(lambda m: "Combat" if m in COMBAT_SKILLS else "Non-combat")

total_xp = by_skill["xp_this"].sum()
combat_xp = by_skill.loc[by_skill["group"] == "Combat", "xp_this"].sum()
if total_xp > 0:
    s1, s2 = st.columns(2)
    s1.metric("Combat skills", f"{combat_xp / total_xp * 100:.0f}% of XP",
              help="Attack, Strength, Defence, Hitpoints, Ranged, Prayer and Magic: "
                   "the skills that count towards combat level.")
    s2.metric("Non-combat skills", f"{(total_xp - combat_xp) / total_xp * 100:.0f}% of XP",
              help="Everything else, including Slayer, which doesn't affect combat level.")

use_xp = measure == "Share of XP"
value_this, value_last = ("xp_this", "xp_last") if use_xp else ("players_this", "players_last")


def group_table(group: str):
    """One side of the split. Shares are WITHIN the group, so each adds up to 100%."""
    g = by_skill[by_skill["group"] == group].copy()
    if g.empty or g[value_this].sum() == 0:
        st.caption("No data this week yet.")
        return
    g["share"] = g[value_this] / g[value_this].sum() * 100
    last_total = g[value_last].sum()
    g["share_last"] = g[value_last] / last_total * 100 if last_total else None
    g["icon"] = g["metric"].map(skill_icon)
    g["skill"] = g["metric"].map(nice_name)
    g = g.sort_values("share", ascending=False)
    # Only show "Last week" once there IS a last week. Before that every
    # cell would just say "None".
    columns = ["icon", "skill", "share", "share_last", value_this]
    if not last_total:
        columns.remove("share_last")
    st.dataframe(
        g[columns],
        column_config={
            "icon": st.column_config.ImageColumn("", width="small"),
            "skill": "Skill",
            "share": st.column_config.ProgressColumn(
                "Share this week", format="%.1f%%", min_value=0, max_value=float(g["share"].max())),
            "share_last": st.column_config.NumberColumn("Last week", format="%.1f%%"),
            value_this: st.column_config.NumberColumn(
                "XP" if use_xp else "Player-days", format="localized"),
        },
        hide_index=True, width="stretch",
        # Tall enough to show every skill without scrolling inside the
        # table: about 35 pixels per row, plus the header row.
        height=(len(g) + 1) * 35 + 3,
    )


left, right = st.columns(2)
with left:
    st.markdown("#### Combat")
    group_table("Combat")
with right:
    st.markdown("#### Non-combat")
    group_table("Non-combat")

# ---------------------------------------------------------------------
# Popular bosses
# ---------------------------------------------------------------------
st.subheader("Popular bosses")
st.caption("Sorted by player-days, so a single player farming one boss can't top the list. "
           "Kills per player-day shows how hard each boss is being farmed.")
bosses = (data[(data["metric_type"] == "boss") & (data["week"] == "this")]
          .groupby("metric").agg(players=("players_gained", "sum"), kills=("total_gain", "sum"))
          .reset_index())
bosses = bosses[bosses["kills"] > 0]
if bosses.empty:
    st.caption("No boss kills recorded this week yet.")
else:
    bosses["boss"] = bosses["metric"].map(nice_name)
    bosses["per_day"] = bosses["kills"] / bosses["players"].where(bosses["players"] > 0)
    bosses = bosses.sort_values(["players", "kills"], ascending=False).head(15)
    st.dataframe(
        bosses[["boss", "players", "kills", "per_day"]],
        column_config={
            "boss": "Boss",
            "players": st.column_config.NumberColumn("Player-days", format="%d"),
            "kills": st.column_config.NumberColumn("Kills", format="localized"),
            "per_day": st.column_config.NumberColumn("Kills per player-day", format="%.1f"),
        },
        hide_index=True, width="stretch",
    )

# ---------------------------------------------------------------------
# Heatmap: skill focus by rank band (always all bands, for comparison)
# ---------------------------------------------------------------------
st.subheader("Skill focus by rank band")
st.caption("Each row is one band's XP this week, split across skills. Rows add up to 100%, "
           "so you can compare how very experienced and more casual players spend their time.")
band_skills = gains[(gains["metric_type"] == "skill") & (gains["metric"] != "overall")
                    & (gains["week"] == "this")]
if hide_hp:
    band_skills = band_skills[band_skills["metric"] != "hitpoints"]
if not band_skills.empty:
    grid = band_skills.pivot_table(index="rank_band", columns="metric",
                                   values="total_gain", aggfunc="sum", fill_value=0)
    grid = grid.div(grid.sum(axis=1), axis=0) * 100          # each row -> shares
    order = grid.mean().sort_values(ascending=False).index   # most-trained skills first
    grid = grid[order].reindex([b for b in BAND_LABELS if b in grid.index])
    heat = go.Figure(go.Heatmap(
        z=grid.values,
        x=[nice_name(m) for m in grid.columns],
        y=[BAND_LABELS[b] for b in grid.index],
        colorscale=[[0, BG], [0.4, ORANGE], [1, YELLOW]],
        hovertemplate="%{y}, %{x}: %{z:.1f}% of XP<extra></extra>",
        colorbar=dict(title="% of XP"),
    ))
    heat.update_layout(height=300)
    heat.update_yaxes(autorange="reversed")   # top band first
    st.plotly_chart(heat, width="stretch")

# ---------------------------------------------------------------------
# Daily activity
# ---------------------------------------------------------------------
st.subheader("Daily activity")
activity = query("SELECT day, rank_band, active_pct, players_measured FROM v_panel_activity "
                 "WHERE day >= UTC_DATE() - INTERVAL 30 DAY ORDER BY day")
if activity.empty:
    st.caption("No activity data yet.")
else:
    fig = go.Figure()
    colours = {"top_10k": YELLOW, "10k_100k": ORANGE, "100k_500k": GREEN, "500k_plus": MUTED}
    for band, label in BAND_LABELS.items():
        b = activity[activity["rank_band"] == band]
        if not b.empty:
            fig.add_trace(go.Scatter(
                x=pd.to_datetime(b["day"]), y=b["active_pct"], mode="lines+markers", name=label,
                line=dict(color=colours[band], width=2),
                customdata=b["players_measured"],
                hovertemplate=label + ": %{y:.0f}% trained (%{customdata} measured)<extra></extra>",
            ))
    fig.update_layout(height=320, title="Share of measured players who gained any XP",
                      yaxis_ticksuffix="%", yaxis_range=[0, 100])
    st.plotly_chart(fig, width="stretch")
