"""
Flipping page: which items have the best buy/sell gap right now?

"Flipping" = buying an item with a low offer and selling it with a
high one. The numbers come from v_item_latest, which already takes the
2% GE tax off.

WHY "PROFIT PER BUY LIMIT" IS THE DEFAULT SORT
----------------------------------------------
Sorting by raw margin puts 1B GP items on top with tiny ROI, which
nobody can realistically flip. Each item has a buy limit (how many you
can buy every 4 hours), so margin x buy limit is the most you could
make per 4-hour window, which is what a flipper actually cares about.
"""

import streamlit as st

from data_access import query
from item_links import item_table
from osrs_style import add_sprites, round_gp, sprite_column

st.title("Flipping finder")
st.caption("Based on the last hour's AVERAGE buy and sell prices, not live offers, "
           "so treat it as a shortlist to check in-game. Margins include the 2% GE tax.")

data = add_sprites(query(
    "SELECT item_id, name, icon, members, buy_limit, buy_price, sell_price, ge_tax, margin, "
    "       roi_pct, profit_per_limit, volume_24h FROM v_item_latest"
))
if data.empty:
    st.info("No price data yet.")
    st.stop()

# ---------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------
f1, f2, f3, f4 = st.columns(4)
min_roi = f1.slider("Minimum ROI %", 0.0, 10.0, 1.0, 0.5)
min_volume = f2.number_input("Minimum traded in 24h", 0, value=100, step=100)
membership = f3.selectbox("Items", ["All", "Members only", "Free-to-play only"])
sort_by = f4.selectbox("Sort by", ["Profit per buy limit", "ROI %", "Margin per item"])

shown = data[(data["roi_pct"] >= min_roi) & (data["volume_24h"].fillna(0) >= min_volume)]
if membership == "Members only":
    shown = shown[shown["members"] == 1]
elif membership == "Free-to-play only":
    shown = shown[shown["members"] == 0]

sort_col = {"Profit per buy limit": "profit_per_limit", "ROI %": "roi_pct",
            "Margin per item": "margin"}[sort_by]
shown = shown.sort_values(sort_col, ascending=False)

shown = round_gp(shown, ["buy_price", "sell_price", "margin", "profit_per_limit"])
st.write(f"{len(shown)} items match.")
item_table(
    shown[["item_id", "sprite", "name", "buy_price", "sell_price", "ge_tax", "margin", "roi_pct",
           "buy_limit", "profit_per_limit", "volume_24h"]],
    # The filters change which rows are shown, so the key includes them.
    # That way a new filter never inherits an old click.
    key=f"flips_{min_roi}_{min_volume}_{membership}_{sort_by}",
    column_config={
        "sprite": sprite_column(),
        "buy_price": st.column_config.NumberColumn("Buy at", format="localized"),
        "sell_price": st.column_config.NumberColumn("Sell at", format="localized"),
        "ge_tax": st.column_config.NumberColumn("Tax", format="localized"),
        "margin": st.column_config.NumberColumn("Margin", format="localized"),
        "roi_pct": st.column_config.NumberColumn("ROI", format="%.2f%%"),
        "buy_limit": st.column_config.NumberColumn("Buy limit", format="localized"),
        "profit_per_limit": st.column_config.NumberColumn("Profit per limit", format="localized"),
        "volume_24h": st.column_config.NumberColumn("Traded 24h", format="localized"),
    },
    width="stretch", height=600,
)
