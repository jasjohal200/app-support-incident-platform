"""Support analytics and BI-ready export.

The dashboard reads these aggregates.  For BI tools, this module exports CSV
files and exposes the SQL views defined in ``app/db.py``
(``v_incident_summary_by_severity`` / ``_by_service`` / ``_by_month``,
``v_sla_breach_summary``, ``v_open_incidents``).  Those CSVs/views are shaped
for ingestion by Power BI (or Excel / Tableau).  Power BI itself is a
Microsoft product and is NOT included in this project - only the
Power BI-ready data layer is.
"""
from __future__ import annotations

import csv
import io
import sqlite3

from .db import VIEW_NAMES, rows_to_dicts
from .incidents import OPEN_STATUSES, list_incidents

EXPORTABLE = {
    "incidents": "SELECT i.*, s.name AS service_name FROM incidents i"
                 " LEFT JOIN services s ON s.id = i.service_id ORDER BY i.id",
    "logs": "SELECT l.*, s.name AS service_name FROM logs l"
            " LEFT JOIN services s ON s.id = l.service_id ORDER BY l.id",
    "services": "SELECT * FROM services ORDER BY name",
    "kb_articles": "SELECT * FROM kb_articles ORDER BY id",
    **{view: f"SELECT * FROM {view}" for view in VIEW_NAMES},
}


def summary(conn: sqlite3.Connection) -> dict:
    incidents = list_incidents(conn)
    open_incidents = [i for i in incidents if i["status"] in OPEN_STATUSES]
    resolved = [i for i in incidents if i.get("resolved_at")]
    breached = [i for i in incidents if i["sla_breached"]]
    mttr = (round(sum(i["age_hours"] for i in resolved) / len(resolved), 2)
            if resolved else None)
    return {
        "total_incidents": len(incidents),
        "open_incidents": len(open_incidents),
        "resolved_incidents": len(resolved),
        "sla_breached_incidents": len(breached),
        "sla_breach_rate_percent": (round(100.0 * len(breached) / len(incidents), 1)
                                    if incidents else 0.0),
        "mttr_hours": mttr,
        "by_severity": rows_to_dicts(conn.execute(
            "SELECT * FROM v_incident_summary_by_severity ORDER BY severity")),
        "by_service": rows_to_dicts(conn.execute(
            "SELECT * FROM v_incident_summary_by_service ORDER BY incident_count DESC")),
        "by_month": rows_to_dicts(conn.execute(
            "SELECT * FROM v_incident_summary_by_month ORDER BY month, severity")),
        "sla_by_severity": rows_to_dicts(conn.execute(
            "SELECT * FROM v_sla_breach_summary ORDER BY severity")),
        "services_by_status": rows_to_dicts(conn.execute(
            "SELECT status, COUNT(*) AS service_count FROM services GROUP BY status")),
        "logs_by_level": rows_to_dicts(conn.execute(
            "SELECT level, COUNT(*) AS log_count FROM logs GROUP BY level")),
    }


def export_csv(conn: sqlite3.Connection, name: str) -> str:
    """Return CSV text for a table/view name in EXPORTABLE (Power BI-ready)."""
    if name not in EXPORTABLE:
        raise ValueError(
            f"unknown export {name!r}; available: {', '.join(sorted(EXPORTABLE))}")
    cursor = conn.execute(EXPORTABLE[name])
    columns = [d[0] for d in cursor.description]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    writer.writerows(cursor.fetchall())
    return buffer.getvalue()


def export_names() -> list[str]:
    return sorted(EXPORTABLE)
