"""
db.py

One function that opens a connection to the database.
Every script that touches the database calls get_connection() from
here, so connection settings only ever live in one spot.

LIBRARY: PyMySQL
----------------
PyMySQL is a MySQL driver written in pure Python. We use it instead of
the official "mysql-connector-python" because it installs cleanly on
Windows and on GitHub Actions with no extra system packages, and TiDB
officially supports it.

WHY ENCRYPTION (TLS) IS SWITCHED ON
-----------------------------------
TiDB Cloud sits on the public internet, so it REFUSES connections that
are not encrypted. TLS (Transport Layer Security, the same thing that
puts the padlock on https websites) encrypts the connection so your
password and data cannot be read in transit.

To check it is talking to the real TiDB server and not an imposter,
TLS needs a list of trusted "certificate authorities". The "certifi"
package ships that list, so it works the same on every machine.
"""

import certifi
import pymysql
import pymysql.cursors

from tracker import config


def get_connection(use_database: bool = True) -> pymysql.connections.Connection:
    """
    Open and return a new database connection.

    use_database:
        True  (normal) = connect straight into the osrs_tracker database.
        False          = connect to the server without picking a database.
                         Only setup_db.py uses this, because the database
                         might not exist yet the first time it runs.

    The caller is responsible for closing the connection. The easiest
    way is a "with" block, which closes it automatically:

        with get_connection() as conn:
            ...
    """
    return pymysql.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        database=config.DB_NAME if use_database else None,
        # Full Unicode support, matching the database's character set.
        charset="utf8mb4",
        # ---- Encryption settings (see the note at the top) ----
        ssl_ca=certifi.where(),     # trusted certificate list
        ssl_verify_cert=True,       # check the server's certificate
        ssl_verify_identity=True,   # check it matches the host name
        # Run this the moment we connect. It sets this session's clock to
        # UTC, so anything using CURRENT_TIMESTAMP (like first_seen and
        # started_at) is stored in UTC, matching the rest of our data.
        init_command="SET time_zone = '+00:00'",
        # DictCursor returns each row as a dictionary, so we can write
        # row["name"] instead of row[1]. Much easier to read.
        cursorclass=pymysql.cursors.DictCursor,
        # autocommit OFF means changes are only saved when we call
        # conn.commit(). If a script crashes halfway through, nothing
        # half-finished gets saved. That keeps the data consistent.
        autocommit=False,
        # Give up after 15 seconds instead of hanging forever if the
        # server is unreachable. Matters on GitHub Actions, where a
        # hung job would burn through the free minutes.
        connect_timeout=15,
    )
