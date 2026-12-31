"""Simulated application health monitoring.

There are no real services behind this demo, so health is simulated in a
controlled, testable way: each service has a status (healthy / degraded /
down / maintenance).  A health check records what a real probe would report
for that status, and ``simulate_failure`` / ``recover`` let you trigger and
clear failures on demand - the same drill a support team runs in a game day.
Triggering a failure also writes centralised logs and, optionally, opens an
incident, mirroring how monitoring would page support.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

from .db import iso, rows_to_dicts, utcnow
from .logs import add_log

# Deterministic probe results per simulated status (no randomness -> no flaky tests).
_PROBE = {
    "healthy": (120, "OK: service responding normally"),
    "degraded": (1450, "SLOW: response time above threshold"),
    "down": (0, "FAIL: connection refused / no response"),
    "maintenance": (0, "MAINTENANCE: planned downtime window"),
}
FAILURE_MODES = ("degraded", "down")


def list_services(conn: sqlite3.Connection) -> list[dict]:
    return rows_to_dicts(conn.execute("SELECT * FROM services ORDER BY name"))


def get_service(conn: sqlite3.Connection, name: str) -> dict | None:
    row = conn.execute("SELECT * FROM services WHERE name = ?", (name,)).fetchone()
    return dict(row) if row else None


def create_service(conn: sqlite3.Connection, *, name: str, description: str = "",
                   owner: str = "", environment: str = "production") -> dict:
    if not name.strip():
        raise ValueError("name is required")
    conn.execute(
        "INSERT INTO services(name, description, owner, environment, status, created_at)"
        " VALUES (?,?,?,?,'healthy',?)",
        (name.strip(), description, owner, environment, iso(utcnow())),
    )
    conn.commit()
    return get_service(conn, name.strip())


def check_health(conn: sqlite3.Connection, service_name: str,
                 now: datetime | None = None) -> dict:
    service = get_service(conn, service_name)
    if service is None:
        raise ValueError(f"unknown service: {service_name!r}")
    status = service["status"]
    probe_status = "down" if status in ("down", "maintenance") else status
    response_ms, message = _PROBE[status]
    checked_at = iso(now or utcnow())
    conn.execute(
        "INSERT INTO health_checks(service_id, status, response_ms, message, checked_at)"
        " VALUES (?,?,?,?,?)",
        (service["id"], probe_status, response_ms, message, checked_at),
    )
    conn.commit()
    return {"service": service_name, "status": probe_status,
            "service_status": status, "response_ms": response_ms,
            "message": message, "checked_at": checked_at}


def check_all(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    return [check_health(conn, s["name"], now=now) for s in list_services(conn)]


def health_history(conn: sqlite3.Connection, service_name: str, limit: int = 20) -> list[dict]:
    return rows_to_dicts(conn.execute(
        "SELECT h.*, s.name AS service_name FROM health_checks h"
        " JOIN services s ON s.id = h.service_id WHERE s.name = ?"
        " ORDER BY h.checked_at DESC, h.id DESC LIMIT ?",
        (service_name, limit),
    ))


def simulate_failure(conn: sqlite3.Connection, service_name: str, mode: str = "down",
                     *, open_incident: bool = True,
                     now: datetime | None = None) -> dict:
    """Trigger a simulated failure: flip status, log it, optionally open an incident."""
    if mode not in FAILURE_MODES:
        raise ValueError(f"mode must be one of {FAILURE_MODES}, got {mode!r}")
    service = get_service(conn, service_name)
    if service is None:
        raise ValueError(f"unknown service: {service_name!r}")
    moment = now or utcnow()
    conn.execute("UPDATE services SET status = ? WHERE id = ?", (mode, service["id"]))
    conn.commit()
    level = "CRITICAL" if mode == "down" else "WARN"
    add_log(conn, service_name=service_name, level=level, source="health-monitor",
            message=f"SIMULATED FAILURE: {service_name} is now {mode}", now=moment)
    incident = None
    if open_incident:
        from .incidents import create_incident
        incident = create_incident(
            conn,
            title=f"{service_name} is {mode} (simulated failure)",
            severity="P1" if mode == "down" else "P2",
            description="Auto-created by health monitoring simulation.",
            category="infrastructure", service_id=service["id"],
            reporter="health-monitor", created_at=moment,
        )
        add_log(conn, service_name=service_name, level="ERROR", source="health-monitor",
                message=f"Incident #{incident['id']} opened for {service_name}",
                incident_id=incident["id"], now=moment)
    check = check_health(conn, service_name, now=moment)
    return {"service": service_name, "mode": mode, "health": check, "incident": incident}


def recover(conn: sqlite3.Connection, service_name: str,
            now: datetime | None = None) -> dict:
    service = get_service(conn, service_name)
    if service is None:
        raise ValueError(f"unknown service: {service_name!r}")
    moment = now or utcnow()
    conn.execute("UPDATE services SET status = 'healthy' WHERE id = ?", (service["id"],))
    conn.commit()
    add_log(conn, service_name=service_name, level="INFO", source="health-monitor",
            message=f"{service_name} recovered: status healthy", now=moment)
    return {"service": service_name, "health": check_health(conn, service_name, now=moment)}
