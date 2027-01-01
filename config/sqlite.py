"""SQLite pragmas for the single-worker PythonAnywhere deploy.

WAL lets readers continue while a write is in flight. The busy
timeout matches OPTIONS timeout so a locked database waits instead
of raising immediately.
"""

from django.db.backends.signals import connection_created


def enable_sqlite_wal(sender, connection, **kwargs):
    """Turn on WAL and a 20s busy timeout for every SQLite connection."""

    if connection.vendor != "sqlite":
        return
    cursor = connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA busy_timeout=20000;")


def connect_sqlite_pragmas():
    """Register the connection_created handler once."""

    connection_created.connect(
        enable_sqlite_wal,
        dispatch_uid="statuswindow.sqlite_wal",
    )
