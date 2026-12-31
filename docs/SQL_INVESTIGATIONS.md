# SQL investigations

Support work is mostly asking the database the right question. This project
ships ten named investigation queries. Each one is runnable three ways:

```bash
python3 -m app query --list
python3 -m app query sla-breaches
# or in the browser / API:
#   GET /api/queries
#   GET /api/queries/sla-breaches
```

The SQL lives in `app/queries.py`; this document explains what each query is
for and how to read the result. All data is synthetic.

## 1. `open-by-severity` — What does the queue look like right now?

First question of any shift handover: how many open incidents, and how bad
are they?

```sql
SELECT severity, COUNT(*) AS open_count
FROM incidents WHERE status IN ('open','in_progress')
GROUP BY severity ORDER BY severity;
```

Reading it: any open P1/P2 is the priority. A growing P3/P4 backlog is a
capacity signal, not an emergency.

## 2. `sla-breaches` — What has already missed its SLA?

```sql
SELECT i.id, i.title, i.severity, i.status,
       COALESCE(s.name,'unassigned') AS service_name,
       i.created_at, i.sla_due_at, i.resolved_at
FROM incidents i LEFT JOIN services s ON s.id = i.service_id
WHERE (i.resolved_at IS NOT NULL AND i.resolved_at > i.sla_due_at)
   OR (i.resolved_at IS NULL AND i.sla_due_at < datetime('now'))
ORDER BY i.severity, i.sla_due_at;
```

Two kinds of breach in one query: resolved late (history, for reporting) and
still open past due (needs escalation now). The seeded data contains both on
purpose so the query returns rows in the demo.

## 3. `sla-at-risk` — What will breach soon if nobody acts?

Open incidents that have used at least 75% of their SLA window. This is the
"escalate before it breaches" list; the same 75% threshold drives the
escalation rules in `app/incidents.py`.

```sql
SELECT id, title, severity, status, created_at, sla_due_at,
       ROUND(100.0 * (julianday('now') - julianday(created_at))
             / (julianday(sla_due_at) - julianday(created_at)), 1)
           AS sla_elapsed_percent
FROM incidents
WHERE status IN ('open','in_progress') AND sla_due_at >= datetime('now')
  AND (julianday('now') - julianday(created_at))
      >= 0.75 * (julianday(sla_due_at) - julianday(created_at))
ORDER BY sla_elapsed_percent DESC;
```

Note the `julianday()` arithmetic: SQLite has no interval type, so date
differences are computed in fractional days and scaled to hours/percent.

## 4. `mttr-by-service` — How long does resolution take, per service?

```sql
SELECT COALESCE(s.name,'unassigned') AS service_name,
       COUNT(i.id) AS resolved_count,
       ROUND(AVG((julianday(i.resolved_at) - julianday(i.created_at)) * 24.0), 2)
           AS avg_resolution_hours
FROM incidents i LEFT JOIN services s ON s.id = i.service_id
WHERE i.resolved_at IS NOT NULL
GROUP BY service_name ORDER BY avg_resolution_hours DESC;
```

Mean time to resolve (MTTR) per service shows where support effort or
runbooks need investment. Read it with the count: an average over one
incident is not a trend.

## 5. `top-error-services` — Which service is shouting loudest?

```sql
SELECT COALESCE(s.name,'unknown') AS service_name, l.level, COUNT(*) AS log_count
FROM logs l LEFT JOIN services s ON s.id = l.service_id
WHERE l.level IN ('ERROR','CRITICAL')
GROUP BY service_name, l.level ORDER BY log_count DESC;
```

The log equivalent of triage: start investigation where errors concentrate.

## 6. `recent-errors` — What just broke?

The latest 20 ERROR/CRITICAL lines across all services, newest first. In an
incident this is how you find the first error after a deploy or a change.

## 7. `repeat-incidents` — What keeps breaking? (problem management)

```sql
SELECT COALESCE(s.name,'unassigned') AS service_name, i.category,
       COUNT(*) AS incident_count
FROM incidents i LEFT JOIN services s ON s.id = i.service_id
GROUP BY service_name, i.category
HAVING COUNT(*) > 1 ORDER BY incident_count DESC;
```

Repeat incidents in the same service/category are candidates for a problem
record and a permanent fix instead of repeated workarounds.

## 8. `monthly-trend` — Is support load growing?

Reads the BI view `v_incident_summary_by_month`: incident count and SLA
breaches by month and severity. This is the table you would chart in a BI
tool (see "BI-ready views" below).

## 9. `unassigned-open` — Queue hygiene

Open incidents with no assignee. Nothing should sit unowned, especially not
a P1/P2.

## 10. `health-latest` — Latest probe result per service

```sql
SELECT s.name AS service_name, s.status AS service_status,
       h.status AS last_check_status, h.response_ms, h.checked_at
FROM services s
LEFT JOIN health_checks h ON h.id = (
    SELECT id FROM health_checks WHERE service_id = s.id
    ORDER BY checked_at DESC, id DESC LIMIT 1)
ORDER BY s.name;
```

The correlated subquery picks the newest health check per service — a common
"latest row per group" pattern worth knowing for support/DBA interviews.

## BI-ready views (Power BI-ready, Power BI not included)

Defined in `app/db.py`, exportable as CSV from the CLI, API or dashboard:

| View | Grain | Use |
|---|---|---|
| `v_incident_summary_by_severity` | one row per severity | KPI cards, SLA reporting |
| `v_incident_summary_by_service` | one row per service | service scorecards, MTTR |
| `v_incident_summary_by_month` | month × severity | trend charts |
| `v_sla_breach_summary` | one row per severity | breach-rate % |
| `v_open_incidents` | one row per open incident | live queue table |

```bash
python3 -m app export v_incident_summary_by_month --out exports/by_month.csv
python3 -m app export incidents --out exports/incidents.csv
```

To use in Power BI: Get Data → Text/CSV (or an SQLite ODBC driver pointed at
the database file), load the views/exports, and build visuals on the
pre-aggregated columns. This project provides that data layer only; Power BI
itself is a Microsoft product and is not bundled here.
