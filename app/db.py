"""SQLite database layer: connection, schema, views and synthetic seed data.

Standard library only (``sqlite3``).  The schema models what a support team
actually tracks: services, incidents, centralised logs, health checks,
escalations and knowledge-base articles.  SQL views at the bottom are shaped
for BI ingestion (for example Power BI's SQLite / CSV connectors); Power BI
itself is not part of this project.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone

DEFAULT_DB_PATH = os.environ.get("APP_DB_PATH", "data/app_support.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS services (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    owner       TEXT NOT NULL DEFAULT '',
    environment TEXT NOT NULL DEFAULT 'production',
    status      TEXT NOT NULL DEFAULT 'healthy'
                CHECK (status IN ('healthy','degraded','down','maintenance')),
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS incidents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    severity     TEXT NOT NULL CHECK (severity IN ('P1','P2','P3','P4')),
    status       TEXT NOT NULL DEFAULT 'open'
                 CHECK (status IN ('open','in_progress','resolved','closed')),
    category     TEXT NOT NULL DEFAULT 'application',
    service_id   INTEGER REFERENCES services(id) ON DELETE SET NULL,
    reporter     TEXT NOT NULL DEFAULT '',
    assignee     TEXT NOT NULL DEFAULT '',
    escalation_level TEXT NOT NULL DEFAULT 'L1'
                 CHECK (escalation_level IN ('L1','L2','L3','management')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    sla_due_at   TEXT NOT NULL,
    resolved_at  TEXT,
    resolution   TEXT NOT NULL DEFAULT '',
    root_cause   TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id  INTEGER REFERENCES services(id) ON DELETE SET NULL,
    incident_id INTEGER REFERENCES incidents(id) ON DELETE SET NULL,
    level       TEXT NOT NULL DEFAULT 'INFO'
                CHECK (level IN ('DEBUG','INFO','WARN','ERROR','CRITICAL')),
    source      TEXT NOT NULL DEFAULT '',
    message     TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS health_checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id  INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    status      TEXT NOT NULL CHECK (status IN ('healthy','degraded','down')),
    response_ms INTEGER NOT NULL,
    message     TEXT NOT NULL DEFAULT '',
    checked_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS escalations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id   INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    from_level    TEXT NOT NULL,
    to_level      TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_articles (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    category   TEXT NOT NULL DEFAULT 'application',
    body       TEXT NOT NULL DEFAULT '',
    tags       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_incidents_status   ON incidents(status);
CREATE INDEX IF NOT EXISTS idx_incidents_severity ON incidents(severity);
CREATE INDEX IF NOT EXISTS idx_incidents_service  ON incidents(service_id);
CREATE INDEX IF NOT EXISTS idx_incidents_created  ON incidents(created_at);
CREATE INDEX IF NOT EXISTS idx_logs_level         ON logs(level);
CREATE INDEX IF NOT EXISTS idx_logs_service       ON logs(service_id);
CREATE INDEX IF NOT EXISTS idx_logs_created       ON logs(created_at);
CREATE INDEX IF NOT EXISTS idx_health_service     ON health_checks(service_id, checked_at);
CREATE INDEX IF NOT EXISTS idx_kb_category        ON kb_articles(category);
"""

VIEWS = """
DROP VIEW IF EXISTS v_incident_summary_by_severity;
CREATE VIEW v_incident_summary_by_severity AS
SELECT severity,
       COUNT(*) AS incident_count,
       SUM(CASE WHEN status IN ('open','in_progress') THEN 1 ELSE 0 END) AS open_count,
       SUM(CASE WHEN status IN ('resolved','closed') THEN 1 ELSE 0 END) AS resolved_count,
       SUM(CASE WHEN resolved_at IS NOT NULL AND resolved_at > sla_due_at THEN 1 ELSE 0 END)
           AS sla_breached_count
FROM incidents GROUP BY severity;

DROP VIEW IF EXISTS v_incident_summary_by_service;
CREATE VIEW v_incident_summary_by_service AS
SELECT COALESCE(s.name, 'unassigned') AS service_name,
       COUNT(i.id) AS incident_count,
       SUM(CASE WHEN i.status IN ('open','in_progress') THEN 1 ELSE 0 END) AS open_count,
       SUM(CASE WHEN i.severity = 'P1' THEN 1 ELSE 0 END) AS p1_count,
       ROUND(AVG(CASE WHEN i.resolved_at IS NOT NULL
                 THEN (julianday(i.resolved_at) - julianday(i.created_at)) * 24.0 END), 2)
           AS avg_resolution_hours
FROM incidents i LEFT JOIN services s ON s.id = i.service_id
GROUP BY COALESCE(s.name, 'unassigned');

DROP VIEW IF EXISTS v_incident_summary_by_month;
CREATE VIEW v_incident_summary_by_month AS
SELECT strftime('%Y-%m', created_at) AS month,
       severity,
       COUNT(*) AS incident_count,
       SUM(CASE WHEN resolved_at IS NOT NULL AND resolved_at > sla_due_at THEN 1 ELSE 0 END)
           AS sla_breached_count
FROM incidents GROUP BY month, severity;

DROP VIEW IF EXISTS v_sla_breach_summary;
CREATE VIEW v_sla_breach_summary AS
SELECT severity,
       COUNT(*) AS total_incidents,
       SUM(CASE WHEN (resolved_at IS NOT NULL AND resolved_at > sla_due_at)
                  OR (resolved_at IS NULL AND sla_due_at < datetime('now'))
                THEN 1 ELSE 0 END) AS breached_count,
       ROUND(100.0 * SUM(CASE WHEN (resolved_at IS NOT NULL AND resolved_at > sla_due_at)
                               OR (resolved_at IS NULL AND sla_due_at < datetime('now'))
                             THEN 1 ELSE 0 END) / COUNT(*), 1) AS breach_rate_percent
FROM incidents GROUP BY severity;

DROP VIEW IF EXISTS v_open_incidents;
CREATE VIEW v_open_incidents AS
SELECT i.id, i.title, i.severity, i.status, i.category,
       COALESCE(s.name, 'unassigned') AS service_name,
       i.assignee, i.escalation_level, i.created_at, i.sla_due_at,
       CASE WHEN i.sla_due_at < datetime('now') THEN 1 ELSE 0 END AS sla_breached
FROM incidents i LEFT JOIN services s ON s.id = i.service_id
WHERE i.status IN ('open','in_progress');
"""

VIEW_NAMES = [
    "v_incident_summary_by_severity",
    "v_incident_summary_by_service",
    "v_incident_summary_by_month",
    "v_sla_breach_summary",
    "v_open_incidents",
]


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    """Store timestamps as naive-UTC ISO strings so SQL text comparison works."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=0).isoformat(sep=" ")


def parse_ts(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    text = value.strip().replace("T", " ").replace("Z", "")
    return datetime.fromisoformat(text)


def connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or DEFAULT_DB_PATH
    if path != ":memory:":
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.executescript(VIEWS)
    conn.commit()


def rows_to_dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- seed data
_SERVICES = [
    ("checkout-api", "Customer checkout and payment handoff API", "Payments team"),
    ("auth-service", "Login, sessions and token issuing", "Identity team"),
    ("inventory-sync", "Nightly + realtime stock synchronisation job", "Supply chain team"),
    ("reporting-portal", "Internal BI / reporting web portal", "Data team"),
    ("notification-worker", "Email and SMS notification queue worker", "Platform team"),
]

_KB = [
    ("Checkout returns HTTP 502 after deploy", "application",
     "Symptoms: checkout-api returns 502s right after a release.\n"
     "Checks: 1) service health page, 2) ERROR logs for 'upstream' in the last hour, "
     "3) recent deploy/config change.\nFix: roll back or restart the unhealthy instance, "
     "then watch error rate for 15 minutes before closing.",
     "checkout,502,deploy,rollback"),
    ("Users cannot log in: token expiry errors", "authentication",
     "Symptoms: auth-service logs 'token expired' for fresh logins.\n"
     "Checks: server clock drift, signing-key rotation, session store health.\n"
     "Fix: resync clock / restore previous signing key, force re-login, monitor.",
     "auth,login,token,session"),
    ("Inventory counts stale or duplicated", "data",
     "Symptoms: stock levels do not match the warehouse system.\n"
     "Checks: inventory-sync job status, last successful run, duplicate-key warnings in logs.\n"
     "Fix: pause sync, reconcile with a full snapshot, re-run, verify sample SKUs.",
     "inventory,sync,data-quality,reconciliation"),
    ("Reporting portal dashboards time out", "performance",
     "Symptoms: reports spin then time out at peak hours.\n"
     "Checks: slow-query logs, report date ranges, database CPU.\n"
     "Fix: narrow default date range, add/refresh indexes, schedule heavy reports off-peak.",
     "reporting,timeout,slow-query,performance"),
    ("Notification queue backlog growing", "infrastructure",
     "Symptoms: emails/SMS delayed, queue depth rising.\n"
     "Checks: worker health, downstream provider status, poison messages in ERROR logs.\n"
     "Fix: scale/restart workers, quarantine poison message, replay queue in batches.",
     "notifications,queue,backlog,worker"),
    ("How to write a root cause analysis (RCA)", "process",
     "Structure: summary, timeline, impact, root cause, detection gap, "
     "corrective actions with owners and dates. Blameless, evidence-based, "
     "link the incident, logs and health checks that support each claim.",
     "rca,postmortem,process"),
]


def seed(conn: sqlite3.Connection, *, force: bool = False) -> dict:
    """Insert synthetic demo data. Idempotent unless ``force`` wipes first."""
    from .incidents import sla_due  # local import: incidents imports db helpers

    init_db(conn)
    existing = conn.execute("SELECT COUNT(*) FROM services").fetchone()[0]
    if existing and not force:
        return {"seeded": False, "reason": "database already contains data"}
    if force:
        for table in ("escalations", "health_checks", "logs", "incidents",
                      "kb_articles", "services"):
            conn.execute(f"DELETE FROM {table}")

    now = utcnow().replace(tzinfo=None)
    service_ids = {}
    for name, desc, owner in _SERVICES:
        cur = conn.execute(
            "INSERT INTO services(name, description, owner, environment, status, created_at)"
            " VALUES (?,?,?,?, 'healthy', ?)",
            (name, desc, owner, "production", iso(now - timedelta(days=90))),
        )
        service_ids[name] = cur.lastrowid

    # (title, severity, status, category, service, hours_ago, resolve_after_hours|None, root_cause)
    demo_incidents = [
        ("Checkout API returning 502 for all customers", "P1", "resolved", "application",
         "checkout-api", 26, 2.5, "Bad config pushed with release; upstream pool emptied."),
        ("Login failures: token expiry errors", "P2", "resolved", "authentication",
         "auth-service", 50, 6.0, "Clock drift on one auth node after patching."),
        ("Inventory counts stale since overnight sync", "P2", "in_progress", "data",
         "inventory-sync", 5, None, ""),
        ("Reporting portal dashboard timeouts at peak", "P3", "open", "performance",
         "reporting-portal", 30, None, ""),  # P3 SLA is 24h -> already breached, on purpose
        ("Notification emails delayed by queue backlog", "P3", "resolved", "infrastructure",
         "notification-worker", 96, 10.0, "Poison message blocked the worker queue."),
        ("Password reset email link expires too quickly", "P4", "open", "authentication",
         "auth-service", 8, None, ""),
        ("Checkout latency above 2s for card payments", "P2", "resolved", "performance",
         "checkout-api", 170, 20.0, "Slow downstream payment provider; added timeout + retry budget."),
        ("Duplicate stock rows after sync retry", "P3", "closed", "data",
         "inventory-sync", 340, 18.0, "Retry without idempotency key created duplicates."),
    ]
    incident_ids = []
    for title, sev, status, cat, svc, hours_ago, resolve_h, root in demo_incidents:
        created = now - timedelta(hours=hours_ago)
        resolved = created + timedelta(hours=resolve_h) if resolve_h else None
        cur = conn.execute(
            "INSERT INTO incidents(title, description, severity, status, category, service_id,"
            " reporter, assignee, escalation_level, created_at, updated_at, sla_due_at,"
            " resolved_at, resolution, root_cause) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (title, f"Synthetic demo incident: {title}.", sev, status, cat,
             service_ids[svc], "demo.reporter", "demo.support",
             "L2" if sev in ("P1", "P2") else "L1",
             iso(created), iso(resolved or created), iso(sla_due(sev, created)),
             iso(resolved) if resolved else None,
             "Fixed and verified with monitoring." if resolved else "", root),
        )
        incident_ids.append(cur.lastrowid)

    demo_logs = [
        ("checkout-api", "ERROR", "gateway", "upstream checkout pool empty, returning 502", 26),
        ("checkout-api", "INFO", "gateway", "rollback complete, error rate back to baseline", 23.5),
        ("auth-service", "ERROR", "auth", "token expired immediately after issue (clock skew)", 50),
        ("auth-service", "WARN", "auth", "login failure rate above threshold", 49),
        ("inventory-sync", "WARN", "sync-job", "sync run finished with 412 stale SKUs", 5),
        ("inventory-sync", "ERROR", "sync-job", "duplicate key on sku upsert, row skipped", 4.5),
        ("reporting-portal", "WARN", "web", "dashboard query exceeded 30s timeout", 30),
        ("notification-worker", "ERROR", "worker", "poison message quarantined after 5 retries", 96),
        ("notification-worker", "INFO", "worker", "queue depth back to normal", 86),
        ("checkout-api", "WARN", "payments", "payment provider latency p95 above 2s", 170),
    ]
    for svc, level, source, message, hours_ago in demo_logs:
        conn.execute(
            "INSERT INTO logs(service_id, level, source, message, created_at) VALUES (?,?,?,?,?)",
            (service_ids[svc], level, source, message, iso(now - timedelta(hours=hours_ago))),
        )

    for name, sid in service_ids.items():
        status = "degraded" if name == "inventory-sync" else "healthy"
        conn.execute(
            "INSERT INTO health_checks(service_id, status, response_ms, message, checked_at)"
            " VALUES (?,?,?,?,?)",
            (sid, status, 850 if status == "degraded" else 120,
             "seeded check", iso(now - timedelta(minutes=5))),
        )
    conn.execute("UPDATE services SET status='degraded' WHERE name='inventory-sync'")

    for title, cat, body, tags in _KB:
        conn.execute(
            "INSERT INTO kb_articles(title, category, body, tags, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (title, cat, body, tags, iso(now - timedelta(days=30)), iso(now - timedelta(days=2))),
        )

    conn.commit()
    return {"seeded": True, "services": len(service_ids),
            "incidents": len(incident_ids), "kb_articles": len(_KB)}
