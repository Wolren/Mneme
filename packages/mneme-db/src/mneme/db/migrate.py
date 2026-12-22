"""
MNEME - Database migration system.
Applies schema changes in order, tracks versions.

Usage:
    from mneme.db.migrate import migrate, get_version
    migrate()
"""

from __future__ import annotations

import hashlib
from importlib import resources

from .config import get_conn


def _migration_files():
    root = resources.files("mneme.db").joinpath("migrations")
    return sorted(
        (entry for entry in root.iterdir() if entry.name.endswith(".sql")),
        key=lambda entry: entry.name,
    )


def get_version(conn=None):
    """Get current migration version. Creates tracking table if needed."""
    owned = conn is None
    if owned:
        conn = get_conn()
    cur = conn.cursor()
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS _migrations (
                id SERIAL PRIMARY KEY,
                filename TEXT NOT NULL UNIQUE,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                checksum TEXT
            )
        """)
        conn.commit()
        cur.execute("SELECT filename FROM _migrations ORDER BY id")
        return {row[0] for row in cur.fetchall()}
    finally:
        cur.close()
        if owned:
            conn.close()


def migrate(conn=None):
    """Apply pending migrations."""
    owned = conn is None
    if owned:
        conn = get_conn()

    applied = get_version(conn)
    cur = conn.cursor()

    migrations = _migration_files()
    pending = [m for m in migrations if m.name not in applied]

    if not pending:
        print("  Database is up to date.")
        cur.close()
        if owned:
            conn.close()
        return

    for path in pending:
        filename = path.name
        print(f"  Applying migration: {filename}")
        sql = path.read_text(encoding="utf-8")
        try:
            cur.execute(sql)
            cur.execute(
                "INSERT INTO _migrations (filename, checksum) VALUES (%s, %s)",
                (filename, hashlib.sha256(sql.encode("utf-8")).hexdigest()),
            )
            conn.commit()
            print("    Done.")
        except Exception as e:
            conn.rollback()
            print(f"    FAILED: {e}")
            cur.close()
            if owned:
                conn.close()
            return

    cur.close()
    if owned:
        conn.close()


if __name__ == "__main__":
    migrate()
