"""Incident CRUD, SLA calculation, breach detection and escalation rules.

Severity / SLA policy (resolution target from creation):
    P1 - critical, service down for many users   ->  4 hours
    P2 - major, key function broken / degraded   ->  8 hours
    P3 - minor, workaround exists                -> 24 hours
    P4 - low, cosmetic / how-to                  -> 72 hours
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from .db import iso, parse_ts, rows_to_dicts, utcnow

SEVERITIES = ("P1", "P2", "P3", "P4")
STATUSES = ("open", "in_progress", "resolved", "closed")
SLA_HOURS = {"P1": 4, "P2": 8, "P3": 24, "P4": 72}
ESCALATION_LEVELS = ("L1", "L2", "L3", "management")
OPEN_STATUSES = ("open", "in_progress")


def sla_due(severity: str, created_at: datetime) -> datetime:
    if severity not in SLA_HOURS:
        raise ValueError(f"severity must be one of {SEVERITIES}, got {severity!r}")
    return created_at + timedelta(hours=SLA_HOURS[severity])


def _now(now: datetime | None) -> datetime:
    return parse_ts(now) if now else utcnow().replace(tzinfo=None)


def _decorate(row: dict, now: datetime) -> dict:
    """Add derived SLA fields support agents actually look at."""
    due = parse_ts(row["sla_due_at"])
    created = parse_ts(row["created_at"])
    resolved = parse_ts(row.get("resolved_at"))
    end = resolved or now
    row["sla_breached"] = bool(due and end > due)
    row["sla_hours_remaining"] = round((due - now).total_seconds() / 3600, 2) if due else None
    total = (due - created).total_seconds() if due and created else 0
    row["sla_elapsed_percent"] = (
        round(100.0 * (end - created).total_seconds() / total, 1) if total else None
    )
    row["age_hours"] = round((end - created).total_seconds() / 3600, 2) if created else None
    return row


def create_incident(conn: sqlite3.Connection, *, title: str, severity: str = "P3",
                    description: str = "", category: str = "application",
                    service_id: int | None = None, service_name: str | None = None,
                    reporter: str = "", assignee: str = "",
                    created_at: datetime | None = None) -> dict:
    if not title or not title.strip():
        raise ValueError("title is required")
    if severity not in SEVERITIES:
        raise ValueError(f"severity must be one of {SEVERITIES}, got {severity!r}")
    if service_id is None and service_name:
        row = conn.execute("SELECT id FROM services WHERE name = ?", (service_name,)).fetchone()
        if row is None:
            raise ValueError(f"unknown service: {service_name!r}")
        service_id = row[0]
    created = _now(created_at)
    cur = conn.execute(
        "INSERT INTO incidents(title, description, severity, status, category, service_id,"
        " reporter, assignee, escalation_level, created_at, updated_at, sla_due_at)"
        " VALUES (?,?,?,'open',?,?,?,?,?,?,?,?)",
        (title.strip(), description, severity, category, service_id, reporter, assignee,
         "L2" if severity == "P1" else "L1", iso(created), iso(created),
         iso(sla_due(severity, created))),
    )
    conn.commit()
    return get_incident(conn, cur.lastrowid, now=created)


def get_incident(conn: sqlite3.Connection, incident_id: int,
                 now: datetime | None = None) -> dict | None:
    row = conn.execute(
        "SELECT i.*, s.name AS service_name FROM incidents i"
        " LEFT JOIN services s ON s.id = i.service_id WHERE i.id = ?",
        (incident_id,),
    ).fetchone()
    return _decorate(dict(row), _now(now)) if row else None


def list_incidents(conn: sqlite3.Connection, *, status: str | None = None,
                   severity: str | None = None, service_name: str | None = None,
                   category: str | None = None, search: str | None = None,
                   breached_only: bool = False,
                   now: datetime | None = None) -> list[dict]:
    sql = ("SELECT i.*, s.name AS service_name FROM incidents i"
           " LEFT JOIN services s ON s.id = i.service_id WHERE 1=1")
    params: list = []
    if status:
        sql += " AND i.status = ?"; params.append(status)
    if severity:
        sql += " AND i.severity = ?"; params.append(severity)
    if category:
        sql += " AND i.category = ?"; params.append(category)
    if service_name:
        sql += " AND s.name = ?"; params.append(service_name)
    if search:
        sql += " AND (i.title LIKE ? OR i.description LIKE ?)"
        params += [f"%{search}%", f"%{search}%"]
    sql += " ORDER BY CASE i.severity WHEN 'P1' THEN 0 WHEN 'P2' THEN 1"
    sql += " WHEN 'P3' THEN 2 ELSE 3 END, i.created_at ASC"
    items = [_decorate(d, _now(now)) for d in rows_to_dicts(conn.execute(sql, params))]
    if breached_only:
        items = [i for i in items if i["sla_breached"] and i["status"] in OPEN_STATUSES]
    return items


def update_incident(conn: sqlite3.Connection, incident_id: int, *,
                    now: datetime | None = None, **fields) -> dict:
    allowed = {"title", "description", "severity", "status", "category",
               "assignee", "reporter", "resolution", "root_cause", "service_id"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"cannot update fields: {sorted(unknown)}")
    current = get_incident(conn, incident_id, now=now)
    if current is None:
        raise ValueError(f"incident {incident_id} not found")
    if "severity" in fields and fields["severity"] not in SEVERITIES:
        raise ValueError(f"severity must be one of {SEVERITIES}")
    if "status" in fields and fields["status"] not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    moment = _now(now)
    updates = dict(fields)
    updates["updated_at"] = iso(moment)
    # Changing severity re-bases the SLA clock from the original creation time.
    if "severity" in fields and fields["severity"] != current["severity"]:
        updates["sla_due_at"] = iso(sla_due(fields["severity"], parse_ts(current["created_at"])))
    if fields.get("status") in ("resolved", "closed") and not current.get("resolved_at"):
        updates["resolved_at"] = iso(moment)
    if fields.get("status") in OPEN_STATUSES:
        updates["resolved_at"] = None
    assignments = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(f"UPDATE incidents SET {assignments} WHERE id = ?",
                 [*updates.values(), incident_id])
    conn.commit()
    return get_incident(conn, incident_id, now=moment)


def resolve_incident(conn: sqlite3.Connection, incident_id: int, *,
                     resolution: str = "", root_cause: str = "",
                     now: datetime | None = None) -> dict:
    fields = {"status": "resolved"}
    if resolution:
        fields["resolution"] = resolution
    if root_cause:
        fields["root_cause"] = root_cause
    return update_incident(conn, incident_id, now=now, **fields)


def delete_incident(conn: sqlite3.Connection, incident_id: int) -> bool:
    cur = conn.execute("DELETE FROM incidents WHERE id = ?", (incident_id,))
    conn.commit()
    return cur.rowcount > 0


def is_breached(incident: dict, now: datetime | None = None) -> bool:
    due = parse_ts(incident["sla_due_at"])
    end = parse_ts(incident.get("resolved_at")) or _now(now)
    return bool(due and end > due)


def escalation_for(incident: dict, now: datetime | None = None) -> tuple[str, str]:
    """Pure escalation policy -> (level, reason). Easy to unit-test / explain.

    Rules, in order:
      * resolved/closed            -> stay at current level
      * SLA breached, P1/P2        -> management
      * SLA breached, P3/P4        -> L3
      * >=75% of SLA elapsed, P1   -> L3 ;  P2 -> L2 (warning before breach)
      * P1 open > 1 hour           -> at least L2
      * otherwise                  -> L1 (P1 starts at L2 on creation)
    """
    moment = _now(now)
    current = incident.get("escalation_level", "L1")
    if incident.get("status") not in OPEN_STATUSES:
        return current, "incident is not open; no escalation"
    severity = incident["severity"]
    created, due = parse_ts(incident["created_at"]), parse_ts(incident["sla_due_at"])
    if due and moment > due:
        if severity in ("P1", "P2"):
            return "management", f"SLA breached for {severity} incident"
        return "L3", f"SLA breached for {severity} incident"
    elapsed_pct = 0.0
    if created and due and due > created:
        elapsed_pct = 100.0 * (moment - created).total_seconds() / (due - created).total_seconds()
    if elapsed_pct >= 75 and severity == "P1":
        return "L3", "P1 at >=75% of SLA window"
    if elapsed_pct >= 75 and severity == "P2":
        return "L2", "P2 at >=75% of SLA window"
    if severity == "P1" and created and moment - created > timedelta(hours=1):
        return "L2", "P1 open for more than 1 hour"
    return ("L2" if severity == "P1" else "L1"), "within SLA; standard handling"


def apply_escalations(conn: sqlite3.Connection,
                      now: datetime | None = None) -> list[dict]:
    """Sweep open incidents, escalate where policy says so, record each change."""
    moment = _now(now)
    changes = []
    for incident in list_incidents(conn, now=moment):
        if incident["status"] not in OPEN_STATUSES:
            continue
        level, reason = escalation_for(incident, now=moment)
        if ESCALATION_LEVELS.index(level) > ESCALATION_LEVELS.index(incident["escalation_level"]):
            conn.execute("UPDATE incidents SET escalation_level = ?, updated_at = ? WHERE id = ?",
                         (level, iso(moment), incident["id"]))
            conn.execute(
                "INSERT INTO escalations(incident_id, from_level, to_level, reason, created_at)"
                " VALUES (?,?,?,?,?)",
                (incident["id"], incident["escalation_level"], level, reason, iso(moment)),
            )
            changes.append({"incident_id": incident["id"],
                            "from_level": incident["escalation_level"],
                            "to_level": level, "reason": reason})
    conn.commit()
    return changes
