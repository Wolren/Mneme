"""Secondary indexes on measurements cost 70% of bulk load time; build them after."""

from __future__ import annotations

# The unique key on (source, source_record_id) stays: replace mode needs it for the audit.
SECONDARY = {
    "idx_meas_substance": "ON measurements (substance_id)",
    "idx_meas_target": "ON measurements (target_id)",
    "idx_meas_metric": "ON measurements (metric_type)",
    "idx_meas_value": "ON measurements (value_nm)",
    "idx_meas_pathway": "ON measurements (signaling_pathway)",
}


def drop_secondary(conn) -> list[str]:
    """Drop the analytic indexes; returns the names dropped."""
    cur = conn.cursor()
    for name in SECONDARY:
        cur.execute(f"DROP INDEX IF EXISTS {name}")
    conn.commit()
    cur.close()
    return list(SECONDARY)


def create_secondary(conn, concurrently: bool = False) -> list[str]:
    """Rebuild the analytic indexes; takes about 20 s per million measurement rows."""
    cur = conn.cursor()
    for name, clause in SECONDARY.items():
        mode = "CONCURRENTLY" if concurrently else ""
        cur.execute(f"CREATE INDEX {mode} {name} {clause}".replace("  ", " "))
        if not concurrently:
            conn.commit()
    if concurrently:
        conn.commit()
    cur.close()
    return list(SECONDARY)
