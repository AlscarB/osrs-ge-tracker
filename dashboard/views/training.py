"""
Training page: what is the player base training and killing?

Data comes from the Wise Old Man panel:
  - 1,000 MAINS (regular accounts) in 4 bands by hours played
  - 750 IRONMEN: 250 each of standard, hardcore and ultimate ironmen
Only GROUP totals are shown, never individual players.

SECTIONS
  1. headline stats for the chosen group
  2. combat vs non-combat split, then a table for each
  3. popular bosses (sorted by how many players, not total kills)
  4. mains vs ironmen: which skills each trains more
  5. heatmap: how every group splits its XP across skills
  6. daily activity: share of each group that trained each day

WHY THIS PAGE DOES ITS MATHS IN PANDAS
--------------------------------------
Every filter combination (group, hide Hitpoints, share vs players)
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

from data_access import prefetch
from osrs_style import BG, GREEN, MUTED, ORANGE, YELLOW, format_gp, icon_url

st.title("Player training")
st.caption(
    "Based on a panel of players tracked on Wise Old Man: 1,000 mains sampled across 4 rank "
    "bands by hours played, plus 250 each of standard, hardcore and ultimate ironmen. WOM "
    "players tend to be more engaged than average, so treat this as a view of active players, "
    "not everyone. Only group totals are shown. Weeks run in UTC."
)

# ---------------------------------------------------------------------
# Labels and groups
# ---------------------------------------------------------------------
# The 7 skills that count towards combat level (the game's own definition).
COMBAT_SKILLS = {"attack", "strength", "defence", "hitpoints", "ranged", "prayer", "magic"}

MAIN_BANDS = {"top_10k": "Top 10k", "10k_100k": "10k to 100k",
              "100k_500k": "100k to 500k", "500k_plus": "500k+"}
IRON_BANDS = {"iron_standard": "Ironman", "iron_hardcore": "Hardcore ironman",
              "iron_ultimate": "Ultimate ironman"}
ALL_BANDS = {**MAIN_BANDS, **IRON_BANDS}

# The choices in the group picker, and which bands each one covers.
GROUP_CHOICES = {
    "All mains": list(MAIN_BANDS),
    **{f"Mains: {label}": [band] for band, label in MAIN_BANDS.items()},
    "All ironmen": list(IRON_BANDS),
    **{label: [band] for band, label in IRON_BANDS.items()},
}

# WOM metric names that don't title-case into the in-game name.
NAME_FIXES = {"runecrafting": "Runecraft"}


def nice_name(metric: str) -> str:
    """'the_fractured_archive' -> 'The Fractured Archive'."""
    return NAME_FIXES.get(metric, metric.replace("_", " ").title())


def skill_icon(metric: str) -> str | None:
    """Wiki skill icons are named like 'Strength icon.png'."""
    return icon_url(f"{nice_name(metric)} icon.png")


def skill_totals(frame: pd.DataFrame, hide_hp: bool) -> pd.DataFrame:
    """This week's skill rows only: no 'overall' (it's the sum of the rest)."""
    s = frame[(frame["metric_type"] == "skill") & (frame["metric"] != "overall")]
    return s[s["metric"] != "hitpoints"] if hide_hp else s


# ---------------------------------------------------------------------
# Data: one query for the last 14 days of group totals
# ---------------------------------------------------------------------
# All three queries start at once (see data_access.prefetch). The
# activity chart is at the bottom of the page, so its data is usually
# ready by the time the page gets there.
q = prefetch(
    gains="SELECT day, rank_band, metric, metric_type, players_measured, players_gained, "
          "total_gain FROM daily_player_gains WHERE day >= UTC_DATE() - INTERVAL 13 DAY",
    panel="SELECT rank_band, COUNT(*) AS n FROM tracked_players "
          "WHERE active = 1 GROUP BY rank_band",
    activity="SELECT day, rank_band, active_pct, players_measured FROM v_panel_activity "
             "WHERE day >= UTC_DATE() - INTERVAL 30 DAY ORDER BY day",
)
with st.spinner("Loading training data..."):
    gains = q["gains"].result()
    panel = q["panel"].result()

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
group_choice = c1.selectbox("Players", list(GROUP_CHOICES))
measure = c2.radio("Measure", ["Share of XP", "Players"], horizontal=True,
                   help="Share of XP: how much was trained. Players: how many player-days "
                        "trained it, so one big grinder can't dominate.")
hide_hp = c3.checkbox("Hide Hitpoints", value=True,
                      help="Hitpoints XP comes automatically with every combat hit, "
                           "so it double counts combat training.")

chosen_bands = GROUP_CHOICES[group_choice]
data = gains[gains["rank_band"].isin(chosen_bands)]

# ---------------------------------------------------------------------
# Headline stats
# ---------------------------------------------------------------------
skills = skill_totals(data, hide_hp)
this_week = skills[skills["week"] == "this"]

overall = data[(data["metric"] == "overall") & (data["metric_type"] == "skill")]
# Latest day that has data. Its active share = gained / measured.
latest_day = overall["day"].max()
latest = overall[overall["day"] == latest_day]
active_pct = (latest["players_gained"].sum() / latest["players_measured"].sum() * 100
              if not latest.empty and latest["players_measured"].sum() else None)
boss_kills = data[(data["metric_type"] == "boss") & (data["week"] == "this")]["total_gain"].sum()
panel_size = int(panel.loc[panel["rank_band"].isin(chosen_bands), "n"].sum()) if not panel.empty else 0

m1, m2, m3, m4 = st.columns(4)
m1.metric("Panel players", f"{panel_size:,}")
m2.metric("Trained on latest day", f"{active_pct:.0f}%" if active_pct is not None else "-",
          help=f"Share of measured players who gained any XP on {latest_day:%d %b}."
          if pd.notna(latest_day) else None)
m3.metric("XP gained this week", format_gp(this_week["total_gain"].sum()))
m4.metric("Boss kills this week", f"{int(boss_kills):,}")

if skills.empty:
    st.info("No data for this group yet. New groups need two snapshots per player first.")
    st.stop()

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
# Mains vs ironmen (always compares the two whole groups)
# ---------------------------------------------------------------------
st.subheader("Mains vs ironmen")
st.caption("Each skill's share of all XP this week, for all mains vs all ironmen. Ironmen "
           "can't buy from the Grand Exchange, so they gather and make their own supplies. "
           "Sorted by how much more of their XP ironmen put into each skill.")

this_week_all = skill_totals(gains[gains["week"] == "this"], hide_hp)
mains = this_week_all[this_week_all["rank_band"].isin(MAIN_BANDS)].groupby("metric")["total_gain"].sum()
irons = this_week_all[this_week_all["rank_band"].isin(IRON_BANDS)].groupby("metric")["total_gain"].sum()

if mains.sum() == 0 or irons.sum() == 0:
    st.caption("Needs a week of data from both mains and ironmen. Check back soon.")
else:
    compare = pd.DataFrame({
        "mains": mains / mains.sum() * 100,
        "irons": irons / irons.sum() * 100,
    }).fillna(0).reset_index()
    # Difference in PERCENTAGE POINTS: if mains put 3% of their XP into
    # Mining and ironmen put 8%, ironmen are +5 points.
    compare["diff"] = compare["irons"] - compare["mains"]
    compare["icon"] = compare["metric"].map(skill_icon)
    compare["skill"] = compare["metric"].map(nice_name)
    compare = compare.sort_values("diff", ascending=False)

    chart_col, table_col = st.columns([3, 2])
    with chart_col:
        ordered = compare.sort_values("diff")
        fig = go.Figure(go.Bar(
            x=ordered["diff"], y=ordered["skill"], orientation="h",
            marker_color=[YELLOW if v > 0 else ORANGE for v in ordered["diff"]],
            hovertemplate="%{y}: %{x:+.1f} points<extra></extra>",
        ))
        fig.update_layout(height=max(360, 22 * len(ordered)),
                          title="Ironmen minus mains, share of XP (percentage points)")
        st.plotly_chart(fig, width="stretch")
    with table_col:
        st.dataframe(
            compare[["icon", "skill", "mains", "irons", "diff"]],
            column_config={
                "icon": st.column_config.ImageColumn("", width="small"),
                "skill": "Skill",
                "mains": st.column_config.NumberColumn("Mains", format="%.1f%%"),
                "irons": st.column_config.NumberColumn("Ironmen", format="%.1f%%"),
                "diff": st.column_config.NumberColumn("Difference", format="%+.1f pts"),
            },
            hide_index=True, width="stretch",
            # Tall enough to show every skill without scrolling (same rule
            # as the combat tables above).
            height=(len(compare) + 1) * 35 + 3,
        )

# ---------------------------------------------------------------------
# Heatmap: skill focus for every group
# ---------------------------------------------------------------------
st.subheader("Skill focus by group")
st.caption("Each row is one group's XP this week, split across skills. Rows add up to 100%, "
           "so you can compare experienced and casual mains, and each ironman type.")
band_skills = this_week_all
if not band_skills.empty:
    grid = band_skills.pivot_table(index="rank_band", columns="metric",
                                   values="total_gain", aggfunc="sum", fill_value=0)
    grid = grid.div(grid.sum(axis=1), axis=0) * 100          # each row -> shares
    order = grid.mean().sort_values(ascending=False).index   # most-trained skills first
    grid = grid[order].reindex([b for b in ALL_BANDS if b in grid.index])
    heat = go.Figure(go.Heatmap(
        z=grid.values,
        x=[nice_name(m) for m in grid.columns],
        y=[ALL_BANDS[b] for b in grid.index],
        colorscale=[[0, BG], [0.4, ORANGE], [1, YELLOW]],
        hovertemplate="%{y}, %{x}: %{z:.1f}% of XP<extra></extra>",
        colorbar=dict(title="% of XP"),
    ))
    heat.update_layout(height=120 + 40 * len(grid))
    heat.update_yaxes(autorange="reversed")   # mains first, then ironmen
    st.plotly_chart(heat, width="stretch")

# ---------------------------------------------------------------------
# Daily activity
# ---------------------------------------------------------------------
st.subheader("Daily activity")
with st.spinner("Loading daily activity..."):
    activity = q["activity"].result()
if activity.empty:
    st.caption("No activity data yet.")
else:
    fig = go.Figure()
    colours = {"top_10k": YELLOW, "10k_100k": ORANGE, "100k_500k": GREEN, "500k_plus": MUTED,
               "iron_standard": "#c0c0c0", "iron_hardcore": "#ff4040", "iron_ultimate": "#e8d9b5"}
    for band, label in ALL_BANDS.items():
        b = activity[activity["rank_band"] == band]
        if not b.empty:
            fig.add_trace(go.Scatter(
                x=pd.to_datetime(b["day"]), y=b["active_pct"], mode="lines+markers", name=label,
                # Ironmen dashed, so the two kinds of account are easy to tell apart.
                line=dict(color=colours[band], width=2,
                          dash="dash" if band in IRON_BANDS else "solid"),
                customdata=b["players_measured"],
                hovertemplate=label + ": %{y:.0f}% trained (%{customdata} measured)<extra></extra>",
            ))
    fig.update_layout(height=340, title="Share of measured players who gained any XP",
                      yaxis_ticksuffix="%", yaxis_range=[0, 100])
    st.plotly_chart(fig, width="stretch")
