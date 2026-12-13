"""
Flipping page: two ways to make GP from the Grand Exchange right now.

TAB 1: FLIPPING
"Flipping" = buying an item with a low offer and selling it with a
high one. The numbers come from v_item_latest, which already takes the
2% GE tax off.

TAB 2: HIGH ALCHING
Buying an item and casting High Level Alchemy on it, which turns it
into a fixed amount of GP and uses up a nature rune. The numbers come
from v_alch_profit (see sql/views.sql for exactly how profit is
worked out and why it uses the instant-buy price).

WHY "PROFIT PER BUY LIMIT" IS THE DEFAULT SORT (BOTH TABS)
----------------------------------------------------------
Sorting by profit per item puts rare, expensive items on top, which
you can only buy a handful of. Each item has a buy limit (how many you
can buy every 4 hours), so profit x buy limit is the most you could
make per 4-hour window, which is what actually matters.

LOADING
Both tabs' queries start at once (prefetch, see data_access.py).
"""

import streamlit as st

from data_access import prefetch
from item_links import item_table
from osrs_style import add_sprites, format_gp, round_gp, sprite_column

st.title("Flipping finder")

q = prefetch(
    flips="SELECT item_id, name, icon, members, buy_limit, buy_price, sell_price, ge_tax, "
          "margin, roi_pct, profit_per_limit, volume_24h FROM v_item_latest",
    alchs="SELECT item_id, name, icon, members, buy_limit, high_alch, buy_price, "
          "nature_price, profit_per_cast, profit_per_limit, volume_24h FROM v_alch_profit",
)

flip_tab, alch_tab = st.tabs(["Flipping", "High alching"])

# =====================================================================
# TAB 1: Flipping
# =====================================================================
with flip_tab:
    st.caption("Based on the last hour's AVERAGE buy and sell prices, not live offers, "
               "so treat it as a shortlist to check in-game. Margins include the 2% GE tax.")

    with st.spinner("Loading prices..."):
        data = add_sprites(q["flips"].result())
    if data.empty:
        st.info("No price data yet.")
    else:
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
            shown[["item_id", "sprite", "name", "buy_price", "sell_price", "ge_tax", "margin",
                   "roi_pct", "buy_limit", "profit_per_limit", "volume_24h"]],
            # The filters change which rows are shown, so the key includes
            # them. That way a new filter never inherits an old click.
            key=f"flips_{min_roi}_{min_volume}_{membership}_{sort_by}",
            column_config={
                "sprite": sprite_column(),
                "buy_price": st.column_config.NumberColumn("Buy at", format="localized"),
                "sell_price": st.column_config.NumberColumn("Sell at", format="localized"),
                "ge_tax": st.column_config.NumberColumn("Tax", format="localized"),
                "margin": st.column_config.NumberColumn("Margin", format="localized"),
                "roi_pct": st.column_config.NumberColumn("ROI", format="%.2f%%"),
                "buy_limit": st.column_config.NumberColumn("Buy limit", format="localized"),
                "profit_per_limit": st.column_config.NumberColumn("Profit per limit",
                                                                  format="localized"),
                "volume_24h": st.column_config.NumberColumn("Traded 24h", format="localized"),
            },
            width="stretch", height=600,
        )

# =====================================================================
# TAB 2: High alching
# =====================================================================
with alch_tab:
    with st.spinner("Loading alch prices..."):
        alchs = add_sprites(q["alchs"].result())

    if alchs.empty:
        # Empty means either no prices yet, or nature runes (item 561)
        # aren't a tracked item, so there's no rune price to use.
        st.info("No alching data yet. This needs current prices for nature runes and items.")
    else:
        nature = alchs["nature_price"].iloc[0]
        st.caption(
            f"Profit per cast = High Alchemy value - the item's instant-buy price - a nature "
            f"rune ({format_gp(nature)} gp right now). Instant-buy prices are the cautious "
            f"choice: if your offer fills cheaper, you make more. Only covers the "
            f"{len(alchs)} items this tracker follows, so some alch items may be missing."
        )

        a1, a2 = st.columns(2)
        # Volume filter: items nobody is selling can't actually be bought
        # in bulk, however good their profit looks on paper.
        alch_min_volume = a1.number_input("Minimum traded in 24h", 0, value=500, step=100,
                                          key="alch_min_volume")
        alch_sort = a2.selectbox("Sort by", ["Profit per buy limit", "Profit per cast"],
                                 key="alch_sort")

        good = alchs[(alchs["profit_per_cast"] > 0)
                     & (alchs["volume_24h"].fillna(0) >= alch_min_volume)]
        good = good.sort_values("profit_per_limit" if alch_sort == "Profit per buy limit"
                                else "profit_per_cast", ascending=False)
        good = round_gp(good, ["buy_price", "profit_per_cast", "profit_per_limit"])

        if good.empty:
            st.info("Nothing alchs for a profit at the moment with these filters. Alch "
                    "profits come and go as prices move, so check back later.")
        else:
            st.write(f"{len(good)} items alch for a profit.")
            item_table(
                good[["item_id", "sprite", "name", "buy_price", "high_alch", "profit_per_cast",
                       "buy_limit", "profit_per_limit", "volume_24h"]],
                key=f"alchs_{alch_min_volume}_{alch_sort}",
                column_config={
                    "sprite": sprite_column(),
                    "buy_price": st.column_config.NumberColumn("Buy at (instant)",
                                                               format="localized"),
                    "high_alch": st.column_config.NumberColumn("Alch value", format="localized"),
                    "profit_per_cast": st.column_config.NumberColumn("Profit per cast",
                                                                     format="localized"),
                    "buy_limit": st.column_config.NumberColumn("Buy limit", format="localized"),
                    "profit_per_limit": st.column_config.NumberColumn("Profit per limit",
                                                                      format="localized"),
                    "volume_24h": st.column_config.NumberColumn("Traded 24h", format="localized"),
                },
                width="stretch", height=600,
            )
