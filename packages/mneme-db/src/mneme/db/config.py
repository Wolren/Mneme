"""PostgreSQL connection settings read from MNEME_* environment variables."""

from __future__ import annotations

import os
from typing import Any


def connection_config() -> dict[str, Any]:
    """Return psycopg2 keyword arguments without embedding credentials."""
    config: dict[str, Any] = {
        "host": os.environ.get("MNEME_HOST", "localhost"),
        "port": int(os.environ.get("MNEME_PORT", "5432")),
        "dbname": os.environ.get("MNEME_DB", "mneme"),
        "user": os.environ.get("MNEME_USER", "postgres"),
    }
    password = os.environ.get("MNEME_PASSWORD")
    if password:
        config["password"] = password
    return config


def connection_dsn() -> str:
    """Return a libpq connection string for DuckDB's postgres scanner."""
    from psycopg2.extensions import make_dsn

    return make_dsn(**connection_config())


def get_conn():
    """Open a PostgreSQL connection using the current environment."""
    import psycopg2

    return psycopg2.connect(**connection_config())
