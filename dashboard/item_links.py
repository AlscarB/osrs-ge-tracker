"""
item_links.py

One shared helper, item_table(), that shows a table of items where
clicking an item's NAME opens that item on the Items page.

Used by the Market, Updates and Flipping pages instead of a plain
st.dataframe, so the click behaviour lives in one place.

HOW IT WORKS
------------
1. The table is drawn with "cell selection" turned on
   (selection_mode="single-cell"). When someone clicks a cell,
   Streamlit re-runs the page and tells us which cell was clicked, as
   (row position, column name), e.g. (3, "name").
2. If the clicked cell is in the name column, we look up that row's
   item ID and call st.switch_page() to go to the Items page with
   ?item=<id> in the address. The Items page already reads that and
   pre-selects the item.
3. Clicks on any other column do nothing.

WHY NOT PLAIN LINKS?
Streamlit's link columns always open in a NEW browser tab and reload
the whole app. Cell selection keeps you in the same tab and is instant.

WHY THE ITEM ID IS KEPT OUT OF THE TABLE
Nobody needs to see item IDs, so the ID column is dropped from what's
shown. We keep the IDs in a separate list in the same order, and the
row position Streamlit gives back picks the right one. (Streamlit says
row positions always refer to the ORIGINAL order, even if the person
sorts the table by clicking a column header, so this stays correct.)
"""

import pandas as pd
import streamlit as st

ITEMS_PAGE = "views/items.py"
NAME_LABEL = "Item (click to open)"
NAME_HELP = "Click an item's name to open its price history on the Items page."


def item_table(df: pd.DataFrame, *, key: str, column_config: dict,
               name_col: str = "name", id_col: str = "item_id", **kwargs) -> None:
    """
    Draw df as a table whose item names open the Items page.

    df            the rows to show. Must include id_col (hidden) and
                  name_col, in the column order you want shown.
    key           a name for this table that's unique on its page.
                  Streamlit needs it to remember which cell was clicked.
    column_config the usual st.dataframe column settings. The name
                  column's label is replaced with NAME_LABEL.
    **kwargs      passed straight to st.dataframe (height, width...).
    """
    # Positions matter (see the notes above), so number the rows 0, 1, 2...
    df = df.reset_index(drop=True)
    ids = df[id_col].tolist()
    shown = df.drop(columns=[id_col])

    config = dict(column_config)
    config[name_col] = st.column_config.TextColumn(NAME_LABEL, help=NAME_HELP)

    event = st.dataframe(
        shown, column_config=config, key=key,
        on_select="rerun", selection_mode="single-cell",
        hide_index=True, **kwargs,
    )

    cells = event.selection.cells
    if cells:
        row, column = cells[0]
        if column == name_col and 0 <= row < len(ids):
            # No need to "un-click" the cell afterwards: when you leave a
            # page, Streamlit forgets the state of that page's tables, so
            # coming back to it starts with nothing selected.
            st.switch_page(ITEMS_PAGE, query_params={"item": str(int(ids[row]))})
