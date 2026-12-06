"""
data_access.py

How the dashboard reads from the database. Every page calls query()
from here, and nothing else in the dashboard touches the database.

WHY THE DASHBOARD HAS ITS OWN DATABASE CODE
-------------------------------------------
The collectors' tracker/db.py reads the FULL-ACCESS login from .env.
The dashboard deliberately uses a different, READ-ONLY login (a user
that can only run SELECT), read from Streamlit's secrets instead:
  - on your PC:          .streamlit/secrets.toml (git-ignored)
  - on Streamlit Cloud:  the app's Secrets settings box
So even if the dashboard's login somehow leaked, nobody could change
or delete any data with it. That's the "principle of least
privilege": give each part of a system only the access it needs.

CACHING
-------
@st.cache_data(ttl=600) remembers each query's result for 600 seconds
(10 minutes). If 20 people open the dashboard in that time, the
database gets asked once, not 20 times. Our data only changes hourly,
so 10 minutes is never noticeably stale.

ONE SHORT CONNECTION PER QUERY
------------------------------
Same lesson as the run log in batch 3: TiDB Cloud closes idle
connections, so we don't hold one open between page loads. Opening a
fresh one takes a fraction of a second, and caching means it rarely
happens anyway.
"""

from decimal import Decimal

import certifi
import pandas as pd
import pymysql
import pymysql.cursors
import streamlit as st


def get_connection() -> pymysql.connections.Connection:
    """Open a read-only connection using the [tidb] block in secrets."""
    s = st.secrets["tidb"]
    return pymysql.connect(
        host=s["host"],
        port=int(s.get("port", 4000)),
        user=s["user"],
        password=s["password"],
        database=s.get("database", "osrs_tracker"),
        charset="utf8mb4",
        # Encrypted connection, same settings as the collectors use.
        ssl_ca=certifi.where(),
        ssl_verify_cert=True,
        ssl_verify_identity=True,
        # Keep the session in UTC so time maths matches the stored data.
        init_command="SET time_zone = '+00:00'",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=15,
    )


def _decimals_to_float(df: pd.DataFrame) -> pd.DataFrame:
    """
    MySQL DECIMAL columns arrive as Python Decimal objects. They're
    exact, but charts and number formatting expect normal floats, so
    convert any column made of Decimals into floats.
    """
    for col in df.columns:
        first = df[col].dropna().head(1)
        if not first.empty and isinstance(first.iloc[0], Decimal):
            df[col] = df[col].astype(float)
    return df


@st.cache_data(ttl=600, show_spinner=False)
def query(sql: str, params: tuple | None = None) -> pd.DataFrame:
    """
    Run a SELECT and return the rows as a pandas DataFrame (a table).

    Always pass values through params with %s placeholders, never by
    pasting them into the SQL text. That's what keeps user input (like
    a picked item) from being able to change the query itself.
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    return _decimals_to_float(pd.DataFrame(rows))
