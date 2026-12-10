"""
data_access.py

How the dashboard reads from the database. Every page calls query() or
prefetch() from here, and nothing else in the dashboard touches the
database.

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

SPEED: THREE TRICKS
-------------------
The dashboard runs on Streamlit's servers and the database is in
Singapore, so every message between them crosses an ocean. Pages used
to be slow because of how MANY of those trips they made, not because
the queries themselves were slow. Three things cut the trips down:

1. CACHING (st.cache_data)
   query() remembers each result for 10 minutes. If 20 people open the
   dashboard in that time, the database gets asked once, not 20 times.
   Our data only changes hourly, so 10 minutes is never noticeably
   stale.

2. REUSING CONNECTIONS (a "connection pool")
   Opening a connection is the expensive bit: before any data moves,
   the two sides swap several messages to set up encryption, about
   half a second to a second across the Pacific. The old code did that
   for EVERY query. Now finished connections go back into a small pool
   and the next query borrows one that's already open, which costs a
   single trip.
   TiDB closes connections that sit idle for a while. Rather than
   checking ("pinging") before every query, which would cost an extra
   trip each time, we just try the query. If the connection turns out
   to be dead, we open a fresh one and run it again. That's safe
   because the dashboard only ever reads.

3. RUNNING QUERIES AT THE SAME TIME (prefetch)
   A page used to ask its questions one after another, so it waited for
   the SUM of all of them. prefetch() starts them all at once in
   background threads, so the page waits about as long as the SLOWEST
   one. The page then draws each section as soon as its own data
   arrives, instead of waiting for everything.
"""

import queue
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from decimal import Decimal

import certifi
import pandas as pd
import pymysql
import pymysql.cursors
import streamlit as st
from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx

# How many connections (and background threads) to keep. Pages run at
# most 6 or so queries at once, and TiDB's free tier is happy with a
# handful of connections, so 4 is plenty.
POOL_SIZE = 4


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
        # IMPORTANT now that connections are reused: without autocommit,
        # the first SELECT starts a transaction, and MySQL-style
        # databases show a transaction the data AS IT WAS when it
        # started. A reused connection would then keep showing the same
        # old snapshot forever and never see new prices. autocommit
        # makes every query see the latest data.
        autocommit=True,
    )


# ---------------------------------------------------------------------
# The connection pool
# ---------------------------------------------------------------------
# st.cache_resource keeps ONE copy of something alive for the whole app
# (every visitor, every page load) until the app restarts. Unlike
# cache_data, it doesn't copy the object, which is what we want for
# shared things like a pool.
#
# The pool is a LifoQueue: "last in, first out", like a stack of plates.
# The connection used most recently goes back on top and gets borrowed
# next, so we mostly use connections that are still warm, and the ones
# at the bottom are the ones left to go idle.
@st.cache_resource
def _pool() -> queue.LifoQueue:
    return queue.LifoQueue(maxsize=POOL_SIZE)


# Only ONE new connection is opened at a time, app-wide.
#
# WHY: when the app first starts, the pool is empty, so all of a page's
# background queries tried to open their own connection at the same
# moment. TiDB's free tier sometimes hangs up on a burst of encrypted
# connections arriving together (the error was SSLEOFError: the server
# closed the connection in the middle of setting up encryption). A lock
# is like a single bathroom key: a thread must hold it to open a
# connection, so they take turns. This only matters while the pool is
# filling up. After that, queries borrow existing connections and never
# touch the lock.
_connect_lock = threading.Lock()
CONNECT_TRIES = 3


def _new_connection() -> pymysql.connections.Connection:
    """
    Open a connection, taking turns with other threads, and try again
    (after a short pause) if the connection attempt itself fails.
    A failed attempt is usually a passing network hiccup, and the
    pause gives it time to clear.
    """
    with _connect_lock:
        for attempt in range(1, CONNECT_TRIES + 1):
            try:
                return get_connection()
            except pymysql.err.OperationalError:
                if attempt == CONNECT_TRIES:
                    raise
                time.sleep(0.5 * attempt)   # 0.5s, then 1s


def _borrow() -> pymysql.connections.Connection:
    """Take an open connection from the pool, or open a new one."""
    try:
        return _pool().get_nowait()
    except queue.Empty:
        return _new_connection()


def _give_back(conn: pymysql.connections.Connection) -> None:
    """Put a connection back for the next query (or close it if the pool's full)."""
    try:
        _pool().put_nowait(conn)
    except queue.Full:
        conn.close()


def _run(sql: str, params: tuple | None) -> list[dict]:
    """
    Run one SELECT on a pooled connection and return the rows.

    If the borrowed connection has been closed by TiDB (or the network
    dropped it), PyMySQL raises OperationalError or InterfaceError. We
    throw that connection away and try once more on a brand-new one.
    """
    conn = _borrow()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    except (pymysql.err.OperationalError, pymysql.err.InterfaceError):
        try:
            conn.close()
        except Exception:
            pass   # it was already dead, nothing to close
        conn = _new_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        except Exception:
            conn.close()
            raise
    except Exception:
        # Any other error (e.g. a typo in the SQL): the connection may be
        # in a confused state, so don't hand it to the next query.
        conn.close()
        raise
    _give_back(conn)
    return rows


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
    return _decimals_to_float(pd.DataFrame(_run(sql, params)))


# ---------------------------------------------------------------------
# Running several queries at once
# ---------------------------------------------------------------------
@st.cache_resource
def _executor() -> ThreadPoolExecutor:
    """A small set of background threads, shared by the whole app."""
    return ThreadPoolExecutor(max_workers=POOL_SIZE, thread_name_prefix="db")


def prefetch(**queries) -> dict[str, Future]:
    """
    Start several queries at once and return straight away.

    Each keyword is a name for the query, and its value is either the
    SQL text or (SQL, params). You get back a dict of "futures": a
    future is a placeholder for an answer that's still being worked
    out. Calling .result() on one waits until that answer is ready
    (instantly if it already is) and returns the DataFrame.

    Example:
        q = prefetch(
            players="SELECT ... FROM player_counts ...",
            flags=("SELECT ... WHERE item_id = %s", (4151,)),
        )
        ...draw the top of the page...
        players = q["players"].result()

    The background threads go through query(), so the 10-minute cache
    still applies. If a query fails, .result() raises its error.
    """
    # Streamlit features like the cache need to know which page run they
    # belong to (the "script run context"). Background threads don't
    # have one, so we hand each thread this run's context first.
    ctx = get_script_run_ctx()

    def task(sql: str, params: tuple | None) -> pd.DataFrame:
        add_script_run_ctx(threading.current_thread(), ctx)
        return query(sql, params)

    futures = {}
    for name, value in queries.items():
        sql, params = (value, None) if isinstance(value, str) else value
        futures[name] = _executor().submit(task, sql, params)
    return futures
