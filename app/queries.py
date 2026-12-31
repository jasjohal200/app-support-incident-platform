"""Named SQL investigation queries a support analyst runs during triage.

Each query is documented in ``docs/SQL_INVESTIGATIONS.md`` (question it
answers, how to read the result) and runnable here via the CLI:

    python3 -m app query open-by-severity
    python3 -m app query --list
"""
from __future__ import annotations

import sqlite3

from .db import rows_to_dicts

QUERIES: dict[str, dict] = {
    "open-by-severity": {
        "description": "Open incident count grouped by severity (queue triage).",
        "sql": """
            SELECT severity, COUNT(*) AS open_count
            FROM incidents WHERE status IN ('open','in_progress')
            GROUP BY severity ORDER BY severity
        """,
    },
    "sla-breaches": {
        "description": "Incidents that breached SLA (open past due, or resolved late).",
        "sql": """
            SELECT i.id, i.title, i.severity, i.status,
                   COALESCE(s.name,'unassigned') AS service_name,
                   i.created_at, i.sla_due_at, i.resolved_at
            FROM incidents i LEFT JOIN services s ON s.id = i.service_id
            WHERE (i.resolved_at IS NOT NULL AND i.resolved_at > i.sla_due_at)
               OR (i.resolved_at IS NULL AND i.sla_due_at < datetime('now'))
            ORDER BY i.severity, i.sla_due_at
        """,
    },
    "sla-at-risk": {
        "description": "Open incidents within 25% of their SLA window expiring.",
        "sql": """
            SELECT id, title, severity, status, created_at, sla_due_at,
                   ROUND(100.0 * (julianday('now') - julianday(created_at))
                         / (julianday(sla_due_at) - julianday(created_at)), 1)
                       AS sla_elapsed_percent
            FROM incidents
            WHERE status IN ('open','in_progress') AND sla_due_at >= datetime('now')
              AND (julianday('now') - julianday(created_at))
                  >= 0.75 * (julianday(sla_due_at) - julianday(created_at))
            ORDER BY sla_elapsed_percent DESC
        """,
    },
    "mttr-by-service": {
        "description": "Mean time to resolve (hours) per service, resolved incidents only.",
        "sql": """
            SELECT COALESCE(s.name,'unassigned') AS service_name,
                   COUNT(i.id) AS resolved_count,
                   ROUND(AVG((julianday(i.resolved_at) - julianday(i.created_at)) * 24.0), 2)
                       AS avg_resolution_hours
            FROM incidents i LEFT JOIN services s ON s.id = i.service_id
            WHERE i.resolved_at IS NOT NULL
            GROUP BY service_name ORDER BY avg_resolution_hours DESC
        """,
    },
    "top-error-services": {
        "description": "Services with the most ERROR/CRITICAL log lines.",
        "sql": """
            SELECT COALESCE(s.name,'unknown') AS service_name, l.level, COUNT(*) AS log_count
            FROM logs l LEFT JOIN services s ON s.id = l.service_id
            WHERE l.level IN ('ERROR','CRITICAL')
            GROUP BY service_name, l.level ORDER BY log_count DESC
        """,
    },
    "recent-errors": {
        "description": "Most recent 20 ERROR/CRITICAL log lines across all services.",
        "sql": """
            SELECT l.created_at, COALESCE(s.name,'unknown') AS service_name,
                   l.level, l.source, l.message
            FROM logs l LEFT JOIN services s ON s.id = l.service_id
            WHERE l.level IN ('ERROR','CRITICAL')
            ORDER BY l.created_at DESC, l.id DESC LIMIT 20
        """,
    },
    "repeat-incidents": {
        "description": "Categories/services with repeat incidents (problem management).",
        "sql": """
            SELECT COALESCE(s.name,'unassigned') AS service_name, i.category,
                   COUNT(*) AS incident_count
            FROM incidents i LEFT JOIN services s ON s.id = i.service_id
            GROUP BY service_name, i.category
            HAVING COUNT(*) > 1 ORDER BY incident_count DESC
        """,
    },
    "monthly-trend": {
        "description": "Incident volume by month and severity (BI / trend reporting).",
        "sql": "SELECT * FROM v_incident_summary_by_month ORDER BY month, severity",
    },
    "unassigned-open": {
        "description": "Open incidents with no assignee (queue hygiene).",
        "sql": """
            SELECT id, title, severity, created_at, sla_due_at
            FROM incidents
            WHERE status IN ('open','in_progress') AND (assignee = '' OR assignee IS NULL)
            ORDER BY severity, created_at
        """,
    },
    "health-latest": {
        "description": "Latest health check result per service.",
        "sql": """
            SELECT s.name AS service_name, s.status AS service_status,
                   h.status AS last_check_status, h.response_ms, h.checked_at
            FROM services s
            LEFT JOIN health_checks h ON h.id = (
                SELECT id FROM health_checks WHERE service_id = s.id
                ORDER BY checked_at DESC, id DESC LIMIT 1)
            ORDER BY s.name
        """,
    },
}


def list_queries() -> list[dict]:
    return [{"name": name, "description": q["description"]}
            for name, q in sorted(QUERIES.items())]


def run_query(conn: sqlite3.Connection, name: str) -> list[dict]:
    if name not in QUERIES:
        raise ValueError(
            f"unknown query {name!r}; available: {', '.join(sorted(QUERIES))}")
    return rows_to_dicts(conn.execute(QUERIES[name]["sql"]))
