# Enterprise Application Support & Incident Management Platform

By **Jas Johal** — a portfolio project for application support / technical
support / production support roles.

A small, complete simulation of the tooling a support team uses every day:
incident tracking with severities and SLAs, escalation rules, service health
monitoring with failures you can trigger on purpose, centralised searchable
logs, a knowledge base, SQL investigation queries, and an analytics
dashboard with BI-ready exports.

**Python 3.12 standard library only.** No pip installs, no frameworks, no
cloud services, no secrets. All data is synthetic and seeded locally into
SQLite.

## Why I built this

Support roles live at the intersection of tickets, logs, SQL and monitoring.
Rather than only describing those skills, I built a working system that
exercises all of them end to end: an incident can be opened by a simulated
health failure, investigated through logs and SQL, matched to a knowledge
base article, escalated by policy as its SLA runs down, resolved with a root
cause, and then counted in the analytics/BI exports.

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        Browser["Browser (HTML dashboard)"]
        CLI["CLI: python3 -m app"]
        API["JSON API clients"]
    end
    subgraph App["app/ package (stdlib only)"]
        Server["server.py<br/>http.server"]
        Incidents["incidents.py<br/>CRUD, SLA, escalation"]
        Health["health.py<br/>simulated probes"]
        Logs["logs.py<br/>centralised logs"]
        KB["knowledge.py<br/>knowledge base"]
        Queries["queries.py<br/>named SQL investigations"]
        Analytics["analytics.py<br/>summary + CSV export"]
        DB["db.py<br/>schema, views, seed"]
    end
    SQLite[("SQLite database<br/>tables + v_* BI views")]
    CSV["CSV exports<br/>(Power BI-ready)"]

    Browser --> Server
    API --> Server
    CLI --> Incidents & Health & Logs & KB & Queries & Analytics
    Server --> Incidents & Health & Logs & KB & Queries & Analytics
    Incidents & Health & Logs & KB & Queries & Analytics --> DB
    DB --> SQLite
    Analytics --> CSV
```

```
app/
  __main__.py    CLI (init, seed, serve, incidents, health, logs, kb, query, export)
  db.py          SQLite schema, BI views, synthetic seed data
  incidents.py   Incident CRUD, P1-P4 SLA calculation, breach + escalation rules
  health.py      Simulated service health checks, trigger/recover failures
  logs.py        Centralised application logs, searchable
  knowledge.py   Knowledge base search, articles linked to incident categories
  queries.py     10 named SQL investigation queries
  analytics.py   Support analytics summary + CSV export (Power BI-ready)
  server.py      Server-rendered HTML dashboard + REST-ish JSON API (http.server)
tests/           unittest suite (29 tests)
docs/
  SQL_INVESTIGATIONS.md   Every named query explained
  INCIDENT_RUNBOOK.md     Triage flow, escalation policy, example RCAs
Dockerfile / docker-compose.yml   Optional container run (untested, see below)
.github/workflows/ci.yml          CI running the test suite
```

## How to run locally

Requires Python 3.12 (any 3.10+ should work). Nothing to install.

```bash
# 1. Seed the synthetic demo database (creates data/app_support.db)
python3 -m app seed

# 2. Start the dashboard + API
python3 -m app serve --port 8000
# Open http://127.0.0.1:8000/
```

Or drive everything from the CLI:

```bash
python3 -m app incidents list --status open
python3 -m app incidents create --title "API errors spiking" --severity P2 --service checkout-api
python3 -m app escalate
python3 -m app health check
python3 -m app health simulate auth-service --mode down
python3 -m app health recover auth-service
python3 -m app logs search --query timeout --level ERROR
python3 -m app kb search --query 502
python3 -m app query --list
python3 -m app query sla-breaches
python3 -m app analytics
python3 -m app export v_incident_summary_by_month --out exports/by_month.csv
```

Use `--db path/to/file.db` (before the subcommand) to point at a different
database, and `python3 -m app seed --force` to reset the demo data.

### Tests

```bash
python3 -m unittest discover -s tests -v
```

29 tests covering incident CRUD, SLA windows and breach detection,
escalation rules, health simulation, log search, knowledge base, named SQL
queries, analytics/CSV export, and the HTTP server (dashboard pages, JSON
API lifecycle, CSV download, error handling).

### Docker (optional, untested)

A `Dockerfile` and `docker-compose.yml` are included for convenience
(`docker compose up --build`, then http://localhost:8000/). Docker was not
available in the environment where this project was built, so the container
path is **provided untested**; plain Python above is the verified path.

## Demo walkthrough (5 minutes)

1. `python3 -m app seed && python3 -m app serve` → open the dashboard.
   Note the open P3 that is already SLA-breached (seeded that way on purpose)
   and the degraded `inventory-sync` service.
2. **Trigger a failure:** `python3 -m app health simulate auth-service --mode down`
   (or `POST /api/health/simulate`). A P1 incident is auto-created and
   CRITICAL logs are written, like monitoring paging support.
3. **Investigate:** search logs for `SIMULATED`, run
   `python3 -m app query recent-errors` and `top-error-services`, open the
   incident page and see the suggested knowledge base articles.
4. **Escalate:** `python3 -m app escalate` — the breached P3 moves to L3 with
   a recorded reason. `python3 -m app query sla-at-risk` shows what is next.
5. **Recover and resolve:** `python3 -m app health recover auth-service`,
   then resolve the P1 with a resolution and root cause.
6. **Report:** open `/analytics`, download `incidents.csv` and the
   `v_incident_summary_by_*` CSVs — the same tables a BI tool would ingest.

## Key features

- **Incidents:** CRUD, severity P1–P4, status workflow, category, service,
  reporter/assignee, resolution + root cause. Severity change re-bases the
  SLA clock from creation time.
- **SLA:** P1 = 4h, P2 = 8h, P3 = 24h, P4 = 72h. Breach detection for open
  and resolved-late incidents; elapsed % and hours remaining on every record.
- **Escalation:** policy engine (breach → L3/management, ≥75% of SLA →
  early warning, P1 open >1h → L2) with an audit table of every change and
  its reason. See `docs/INCIDENT_RUNBOOK.md`.
- **Health monitoring (simulated):** five seeded services, deterministic
  probes, trigger `degraded`/`down` failures and recover them. Failures log
  centrally and can auto-open incidents. This is a simulation — there are no
  real services behind it.
- **Centralised logs:** one searchable store (text, level, service,
  incident), plus an error summary per service.
- **SQL investigations:** 10 named, documented, runnable queries
  (`docs/SQL_INVESTIGATIONS.md`), from queue triage to MTTR and repeat
  incidents for problem management.
- **Knowledge base:** searchable runbook articles linked to incident
  categories; incident pages suggest relevant articles.
- **Analytics + BI export:** dashboard KPIs (open, breached, breach rate,
  MTTR), breakdowns by severity/service/month, CSV export of tables and SQL
  views (`v_incident_summary_by_severity`, `_by_service`, `_by_month`,
  `v_sla_breach_summary`, `v_open_incidents`).

### About Power BI (honest note)

Power BI itself is **not** included in this project — it is a Microsoft
product. What is included is the Power BI-ready data layer: pre-aggregated
SQL views and CSV exports shaped for ingestion (Power BI: Get Data →
Text/CSV, or an SQLite ODBC connection to the database file). The same
exports work in Excel or Tableau.

## API summary

| Method | Route | Purpose |
|---|---|---|
| GET | `/`, `/incidents`, `/incidents/<id>`, `/health`, `/logs`, `/kb`, `/analytics` | HTML pages |
| GET / POST | `/api/incidents` | list (filters: status, severity, service, category, q, breached) / create |
| GET / PUT / DELETE | `/api/incidents/<id>` | fetch / update / delete |
| POST | `/api/incidents/<id>/resolve` | resolve with resolution + root cause |
| POST | `/api/escalations/run` | run escalation sweep |
| GET | `/api/health` | check all services |
| POST | `/api/health/simulate`, `/api/health/recover` | trigger / clear simulated failure |
| GET / POST | `/api/logs`, `/api/kb` | search / add |
| GET | `/api/analytics`, `/api/queries`, `/api/queries/<name>` | analytics + SQL investigations |
| GET | `/export/<name>.csv` | CSV export (tables + `v_*` views) |

There is no authentication — this is a local demo. Do not expose it to a
network you do not trust.

## Skills demonstrated

- **Application/production support workflow:** triage, severity/SLA handling,
  escalation, runbooks, knowledge base, RCA writing.
- **SQL:** schema design with constraints/indexes, joins, `GROUP BY`/`HAVING`,
  date arithmetic with `julianday()`, correlated subqueries (latest health
  check per service), aggregate BI views.
- **Python:** clean modular package, `sqlite3`, `http.server`, `argparse`,
  `csv`/`json`, no third-party dependencies.
- **Monitoring concepts:** health probes, degraded vs down, alert-to-incident
  flow, error-log triage, MTTR and SLA breach reporting.
- **Testing & CI:** `unittest` suite with an in-process HTTP smoke test,
  GitHub Actions workflow, incremental Git history.

## Troubleshooting

- **`ModuleNotFoundError: No module named 'app'`** — run commands from the
  project root directory (the folder containing `app/`).
- **Port already in use** — pick another: `python3 -m app serve --port 8010`.
- **Empty dashboard / no incidents** — seed first: `python3 -m app seed`.
  To reset demo data: `python3 -m app seed --force`.
- **Database locked** — SQLite allows one writer at a time; stop other
  processes using the same `--db` file, or use a different `--db` path.
- **Timestamps look like UTC** — they are. All times are stored in UTC so
  SLA maths and SQL comparisons stay consistent.

## Interview talking points

- Why severity drives both the SLA clock and the starting escalation level,
  and why upgrading severity re-bases the clock from creation (user wait
  time) instead of from the upgrade.
- The 75%-of-SLA early-warning escalation: escalate *before* breach, not
  after, and record the reason for audit.
- How a simulated failure flows through health check → log → auto-incident →
  KB suggestion → resolution → analytics, mirroring a real monitoring stack.
- SQL choices: `julianday()` for SLA/MTTR maths, `HAVING` for repeat
  incidents, correlated subquery for "latest check per service", views as a
  stable BI contract.
- Trade-offs of stdlib-only: zero install friction and full transparency,
  at the cost of hand-rolled routing/HTML and no auth — fine for a local
  demo, and I can explain what I would add (framework, auth, Postgres,
  real probes, alerting) for production.
- Honest scope: health checks are simulated, data is synthetic, and the BI
  layer is Power BI-ready exports/views rather than Power BI itself.

## Licence

MIT — see `LICENSE` if present; otherwise treat as MIT for portfolio review.
