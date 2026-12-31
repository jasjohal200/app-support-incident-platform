"""Centralised application logs: stored in SQLite and searchable.

In production this role is played by tools like Splunk / ELK / CloudWatch.
Here the same support workflow is reproduced locally: one searchable store,
filter by service, level, incident or free text.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

from .db import iso, rows_to_dicts, utcnow

LEVELS = ("DEBUG", "INFO", "WARN", "ERROR", "CRITICAL")


def add_log(conn: sqlite3.Connection, *, message: str, level: str = "INFO",
            service_name: str | None = None, service_id: int | None = None,
            source: str = "", incident_id: int | None = None,
            now: datetime | None = None) -> dict:
    if level not in LEVELS:
        raise ValueError(f"level must be one of {LEVELS}, got {level!r}")
    if not message.strip():
        raise ValueError("message is required")
    if service_id is None and service_name:
        row = conn.execute("SELECT id FROM services WHERE name = ?", (service_name,)).fetchone()
        if row is None:
            raise ValueError(f"unknown service: {service_name!r}")
        service_id = row[0]
    cur = conn.execute(
        "INSERT INTO logs(service_id, incident_id, level, source, message, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (service_id, incident_id, level, source, message.strip(), iso(now or utcnow())),
    )
    conn.commit()
    row = conn.execute(
        "SELECT l.*, s.name AS service_name FROM logs l"
        " LEFT JOIN services s ON s.id = l.service_id WHERE l.id = ?", (cur.lastrowid,)
    ).fetchone()
    return dict(row)


def search_logs(conn: sqlite3.Connection, *, query: str | None = None,
                level: str | None = None, service_name: str | None = None,
                incident_id: int | None = None, since: str | None = None,
                limit: int = 100) -> list[dict]:
    sql = ("SELECT l.*, s.name AS service_name FROM logs l"
           " LEFT JOIN services s ON s.id = l.service_id WHERE 1=1")
    params: list = []
    if query:
        sql += " AND (l.message LIKE ? OR l.source LIKE ?)"
        params += [f"%{query}%", f"%{query}%"]
    if level:
        if level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        sql += " AND l.level = ?"; params.append(level)
    if service_name:
        sql += " AND s.name = ?"; params.append(service_name)
    if incident_id is not None:
        sql += " AND l.incident_id = ?"; params.append(incident_id)
    if since:
        sql += " AND l.created_at >= ?"; params.append(since)
    sql += " ORDER BY l.created_at DESC, l.id DESC LIMIT ?"
    params.append(int(limit))
    return rows_to_dicts(conn.execute(sql, params))


def error_summary(conn: sqlite3.Connection) -> list[dict]:
    """Error/critical counts per service - first thing to check in triage."""
    return rows_to_dicts(conn.execute(
        "SELECT COALESCE(s.name,'unknown') AS service_name, l.level, COUNT(*) AS log_count"
        " FROM logs l LEFT JOIN services s ON s.id = l.service_id"
        " WHERE l.level IN ('ERROR','CRITICAL')"
        " GROUP BY service_name, l.level ORDER BY log_count DESC"
    ))
