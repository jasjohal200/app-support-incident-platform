"""Server-rendered HTML dashboard + REST-ish JSON API via ``http.server``.

No web framework, no JavaScript dependencies: plain HTML tables a support
team could read at a glance, plus JSON endpoints for tooling.

Routes
------
HTML :  /  /incidents  /incidents/<id>  /health  /logs?q=  /kb?q=  /analytics
JSON :  GET/POST /api/incidents, GET/PUT/DELETE /api/incidents/<id>,
        POST /api/incidents/<id>/resolve, POST /api/escalations/run,
        GET /api/health, POST /api/health/simulate, POST /api/health/recover,
        GET /api/logs?q=&level=&service=, GET /api/kb?q=,
        GET /api/analytics, GET /api/queries, GET /api/queries/<name>
CSV  :  GET /export/<name>.csv   (incidents, logs, services, kb_articles,
        or any v_* summary view - Power BI-ready)
"""
from __future__ import annotations

import html
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import analytics, health, incidents, knowledge, logs, queries
from .db import connect, init_db, seed

_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:2rem auto;
max-width:1000px;padding:0 1rem;color:#1a1a1a;line-height:1.45}
nav a{margin-right:1rem} table{border-collapse:collapse;width:100%;margin:1rem 0}
th,td{border:1px solid #ccc;padding:.4rem .6rem;text-align:left;font-size:.92rem}
th{background:#f0f0f0} .card{display:inline-block;border:1px solid #ccc;border-radius:8px;
padding:1rem;margin:.3rem;min-width:150px} .card b{font-size:1.6rem;display:block}
.P1{color:#b00020;font-weight:700}.P2{color:#d35400;font-weight:700}
.breached{color:#b00020;font-weight:700}.healthy{color:#137333}.down{color:#b00020;font-weight:700}
.degraded{color:#d35400} code{background:#f0f0f0;padding:.1rem .3rem;border-radius:4px}
pre{white-space:pre-wrap;background:#f7f7f7;padding:1rem;border-radius:8px}
"""


def _page(title: str, body: str) -> bytes:
    nav = ("<nav><a href='/'>Dashboard</a><a href='/incidents'>Incidents</a>"
           "<a href='/health'>Health</a><a href='/logs'>Logs</a>"
           "<a href='/kb'>Knowledge base</a><a href='/analytics'>Analytics</a></nav>")
    doc = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
           f"<title>{html.escape(title)}</title><style>{_CSS}</style></head>"
           f"<body>{nav}<h1>{html.escape(title)}</h1>{body}"
           f"<hr><p><small>Synthetic demo data. Python standard library only.</small></p>"
           f"</body></html>")
    return doc.encode()


def _table(rows: list[dict], columns: list[str]) -> str:
    if not rows:
        return "<p>No records.</p>"
    head = "".join(f"<th>{html.escape(c)}</th>" for c in columns)
    body = ""
    for row in rows:
        cells = ""
        for col in columns:
            value = row.get(col, "")
            text = html.escape("" if value is None else str(value))
            cls = text if col in ("severity", "status") and text in (
                "P1", "P2", "healthy", "degraded", "down") else ""
            if col == "sla_breached" and value in (1, True):
                text, cls = "BREACHED", "breached"
            cells += f"<td class='{cls}'>{text}</td>"
        body += f"<tr>{cells}</tr>"
    return f"<table><tr>{head}</tr>{body}</table>"


class App:
    """Holds the DB path; one fresh connection per request (sqlite + threads)."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        conn = connect(db_path)
        try:
            init_db(conn)
            seed(conn)
        finally:
            conn.close()

    def conn(self) -> sqlite3.Connection:
        return connect(self.db_path)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AppSupport/1.0"

        def log_message(self, *args):  # keep console / test output clean
            pass

        # ---------------------------------------------------------- helpers
        def _send(self, status, body: bytes, content_type="text/html; charset=utf-8",
                  extra_headers=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, payload):
            self._send(status, json.dumps(payload, indent=2).encode(),
                       "application/json")

        def _body_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            return json.loads(self.rfile.read(length) or b"{}")

        # ------------------------------------------------------------- GET
        def do_GET(self):
            parsed = urlparse(self.path)
            path, params = parsed.path.rstrip("/") or "/", parse_qs(parsed.query)
            q = lambda name: (params.get(name) or [None])[0]  # noqa: E731
            conn = app.conn()
            try:
                if path == "/":
                    s = analytics.summary(conn)
                    cards = "".join(
                        f"<div class='card'><b>{html.escape(str(v))}</b>{html.escape(k)}</div>"
                        for k, v in [
                            ("Total incidents", s["total_incidents"]),
                            ("Open", s["open_incidents"]),
                            ("SLA breached", s["sla_breached_incidents"]),
                            ("Breach rate %", s["sla_breach_rate_percent"]),
                            ("MTTR (hours)", s["mttr_hours"]),
                        ])
                    open_rows = incidents.list_incidents(conn)
                    open_rows = [i for i in open_rows if i["status"] in incidents.OPEN_STATUSES]
                    body = (cards + "<h2>Open incidents (severity order)</h2>" + _table(
                        open_rows, ["id", "title", "severity", "status", "service_name",
                                    "assignee", "escalation_level", "sla_due_at", "sla_breached"])
                        + "<h2>Service health</h2>" + _table(
                            health.list_services(conn), ["name", "status", "owner", "environment"]))
                    self._send(200, _page("Support dashboard", body))
                elif path == "/incidents":
                    rows = incidents.list_incidents(
                        conn, status=q("status"), severity=q("severity"), search=q("q"))
                    links = "".join(
                        f"<p><a href='/incidents/{r['id']}'>#{r['id']} {html.escape(r['title'])}</a></p>"
                        for r in rows)
                    self._send(200, _page("Incidents", _table(
                        rows, ["id", "title", "severity", "status", "category", "service_name",
                               "assignee", "sla_due_at", "sla_breached"]) + links))
                elif match := re.fullmatch(r"/incidents/(\d+)", path):
                    incident = incidents.get_incident(conn, int(match.group(1)))
                    if not incident:
                        return self._json(404, {"error": "incident not found"})
                    articles = knowledge.articles_for_incident(conn, incident)
                    body = ("<pre>" + html.escape(json.dumps(incident, indent=2, default=str))
                            + "</pre><h2>Suggested knowledge base articles</h2>"
                            + _table(articles, ["id", "title", "category", "tags"]))
                    self._send(200, _page(f"Incident #{incident['id']}", body))
                elif path == "/health":
                    results = health.check_all(conn)
                    self._send(200, _page("Service health", _table(
                        results, ["service", "status", "response_ms", "message", "checked_at"])))
                elif path == "/logs":
                    rows = logs.search_logs(conn, query=q("q"), level=q("level"),
                                            service_name=q("service"))
                    form = ("<form><input name='q' placeholder='search text'>"
                            "<input name='level' placeholder='ERROR'>"
                            "<button>Search</button></form>")
                    self._send(200, _page("Centralised logs", form + _table(
                        rows, ["created_at", "service_name", "level", "source", "message"])))
                elif path == "/kb":
                    rows = knowledge.search_articles(conn, query=q("q"), category=q("category"))
                    body = "".join(
                        f"<h3>{html.escape(a['title'])}</h3><p><small>{html.escape(a['category'])}"
                        f" | {html.escape(a['tags'])}</small></p><pre>{html.escape(a['body'])}</pre>"
                        for a in rows) or "<p>No articles.</p>"
                    form = "<form><input name='q' placeholder='search KB'><button>Search</button></form>"
                    self._send(200, _page("Knowledge base", form + body))
                elif path == "/analytics":
                    s = analytics.summary(conn)
                    body = ("<h2>By severity</h2>" + _table(s["by_severity"], list(s["by_severity"][0]) if s["by_severity"] else [])
                            + "<h2>By service</h2>" + _table(s["by_service"], list(s["by_service"][0]) if s["by_service"] else [])
                            + "<h2>By month</h2>" + _table(s["by_month"], list(s["by_month"][0]) if s["by_month"] else [])
                            + "<h2>CSV exports (Power BI-ready)</h2><ul>"
                            + "".join(f"<li><a href='/export/{n}.csv'>{n}.csv</a></li>"
                                      for n in analytics.export_names()) + "</ul>"
                            + "<p>Power BI itself is not included; these CSVs and the "
                              "<code>v_*</code> SQL views are shaped for Power BI ingestion.</p>")
                    self._send(200, _page("Support analytics", body))
                elif path == "/api/incidents":
                    self._json(200, incidents.list_incidents(
                        conn, status=q("status"), severity=q("severity"),
                        service_name=q("service"), category=q("category"), search=q("q"),
                        breached_only=q("breached") == "true"))
                elif match := re.fullmatch(r"/api/incidents/(\d+)", path):
                    incident = incidents.get_incident(conn, int(match.group(1)))
                    self._json(200 if incident else 404,
                               incident or {"error": "incident not found"})
                elif path == "/api/health":
                    self._json(200, health.check_all(conn))
                elif path == "/api/logs":
                    self._json(200, logs.search_logs(
                        conn, query=q("q"), level=q("level"), service_name=q("service")))
                elif path == "/api/kb":
                    self._json(200, knowledge.search_articles(
                        conn, query=q("q"), category=q("category")))
                elif path == "/api/analytics":
                    self._json(200, analytics.summary(conn))
                elif path == "/api/queries":
                    self._json(200, queries.list_queries())
                elif match := re.fullmatch(r"/api/queries/([\w-]+)", path):
                    self._json(200, queries.run_query(conn, match.group(1)))
                elif match := re.fullmatch(r"/export/([\w]+)\.csv", path):
                    name = match.group(1)
                    self._send(200, analytics.export_csv(conn, name).encode(),
                               "text/csv",
                               {"Content-Disposition": f"attachment; filename={name}.csv"})
                else:
                    self._json(404, {"error": f"not found: {path}"})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            finally:
                conn.close()

        # ------------------------------------------------------------ POST
        def do_POST(self):
            path = urlparse(self.path).path.rstrip("/") or "/"
            conn = app.conn()
            try:
                data = self._body_json()
                if path == "/api/incidents":
                    created = incidents.create_incident(
                        conn, title=data.get("title", ""),
                        severity=data.get("severity", "P3"),
                        description=data.get("description", ""),
                        category=data.get("category", "application"),
                        service_name=data.get("service_name"),
                        reporter=data.get("reporter", ""), assignee=data.get("assignee", ""))
                    self._json(201, created)
                elif match := re.fullmatch(r"/api/incidents/(\d+)/resolve", path):
                    self._json(200, incidents.resolve_incident(
                        conn, int(match.group(1)), resolution=data.get("resolution", ""),
                        root_cause=data.get("root_cause", "")))
                elif path == "/api/escalations/run":
                    self._json(200, {"escalations": incidents.apply_escalations(conn)})
                elif path == "/api/health/simulate":
                    self._json(200, health.simulate_failure(
                        conn, data.get("service", ""), data.get("mode", "down"),
                        open_incident=data.get("open_incident", True)))
                elif path == "/api/health/recover":
                    self._json(200, health.recover(conn, data.get("service", "")))
                elif path == "/api/logs":
                    self._json(201, logs.add_log(
                        conn, message=data.get("message", ""), level=data.get("level", "INFO"),
                        service_name=data.get("service_name"), source=data.get("source", "")))
                elif path == "/api/kb":
                    self._json(201, knowledge.create_article(
                        conn, title=data.get("title", ""), body=data.get("body", ""),
                        category=data.get("category", "application"),
                        tags=data.get("tags", "")))
                else:
                    self._json(404, {"error": f"not found: {path}"})
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})
            finally:
                conn.close()

        def do_PUT(self):
            match = re.fullmatch(r"/api/incidents/(\d+)", urlparse(self.path).path.rstrip("/"))
            if not match:
                return self._json(404, {"error": "not found"})
            conn = app.conn()
            try:
                self._json(200, incidents.update_incident(
                    conn, int(match.group(1)), **self._body_json()))
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})
            finally:
                conn.close()

        def do_DELETE(self):
            match = re.fullmatch(r"/api/incidents/(\d+)", urlparse(self.path).path.rstrip("/"))
            if not match:
                return self._json(404, {"error": "not found"})
            conn = app.conn()
            try:
                deleted = incidents.delete_incident(conn, int(match.group(1)))
                self._json(200 if deleted else 404, {"deleted": deleted})
            finally:
                conn.close()

    return Handler


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    app = App(db_path)
    return ThreadingHTTPServer((host, port), make_handler(app))


def main(db_path: str, host: str = "127.0.0.1", port: int = 8000) -> None:
    server = serve(db_path, host, port)
    print(f"Support dashboard: http://{host}:{port}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
