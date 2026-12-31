"""Command-line interface.

Examples:
    python3 -m app init
    python3 -m app seed --force
    python3 -m app serve --port 8000
    python3 -m app incidents list --status open
    python3 -m app incidents create --title "API down" --severity P1 --service checkout-api
    python3 -m app incidents resolve 3 --resolution "Restarted worker" --root-cause "OOM"
    python3 -m app escalate
    python3 -m app health check
    python3 -m app health simulate auth-service --mode down
    python3 -m app health recover auth-service
    python3 -m app logs search --query timeout --level ERROR
    python3 -m app kb search --query 502
    python3 -m app query --list
    python3 -m app query sla-breaches
    python3 -m app analytics
    python3 -m app export incidents --out exports/incidents.csv
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import analytics, health, incidents, knowledge, logs, queries, server
from .db import DEFAULT_DB_PATH, connect, init_db, seed


def _print(payload) -> None:
    print(json.dumps(payload, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="app", description="Application Support & Incident Management Platform")
    parser.add_argument("--db", default=DEFAULT_DB_PATH,
                        help="SQLite database path (default: %(default)s)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create schema + views")
    seed_p = sub.add_parser("seed", help="insert synthetic demo data")
    seed_p.add_argument("--force", action="store_true", help="wipe and re-seed")

    serve_p = sub.add_parser("serve", help="run the HTML dashboard + JSON API")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)

    inc = sub.add_parser("incidents", help="incident operations").add_subparsers(
        dest="action", required=True)
    list_p = inc.add_parser("list")
    list_p.add_argument("--status"); list_p.add_argument("--severity")
    list_p.add_argument("--service"); list_p.add_argument("--search")
    list_p.add_argument("--breached", action="store_true")
    create_p = inc.add_parser("create")
    create_p.add_argument("--title", required=True)
    create_p.add_argument("--severity", default="P3", choices=incidents.SEVERITIES)
    create_p.add_argument("--description", default="")
    create_p.add_argument("--category", default="application")
    create_p.add_argument("--service")
    create_p.add_argument("--reporter", default="")
    create_p.add_argument("--assignee", default="")
    show_p = inc.add_parser("show"); show_p.add_argument("id", type=int)
    resolve_p = inc.add_parser("resolve"); resolve_p.add_argument("id", type=int)
    resolve_p.add_argument("--resolution", default="")
    resolve_p.add_argument("--root-cause", default="")

    sub.add_parser("escalate", help="run the escalation sweep over open incidents")

    health_p = sub.add_parser("health", help="service health").add_subparsers(
        dest="action", required=True)
    health_p.add_parser("check", help="check all services")
    sim_p = health_p.add_parser("simulate", help="trigger a simulated failure")
    sim_p.add_argument("service"); sim_p.add_argument(
        "--mode", default="down", choices=health.FAILURE_MODES)
    sim_p.add_argument("--no-incident", action="store_true")
    rec_p = health_p.add_parser("recover"); rec_p.add_argument("service")

    logs_p = sub.add_parser("logs", help="centralised logs").add_subparsers(
        dest="action", required=True)
    search_p = logs_p.add_parser("search")
    search_p.add_argument("--query"); search_p.add_argument("--level")
    search_p.add_argument("--service"); search_p.add_argument("--limit", type=int, default=50)

    kb_p = sub.add_parser("kb", help="knowledge base").add_subparsers(
        dest="action", required=True)
    kb_search = kb_p.add_parser("search")
    kb_search.add_argument("--query"); kb_search.add_argument("--category")

    query_p = sub.add_parser("query", help="run a named SQL investigation query")
    query_p.add_argument("name", nargs="?")
    query_p.add_argument("--list", action="store_true", dest="list_queries")

    sub.add_parser("analytics", help="print support analytics summary as JSON")

    export_p = sub.add_parser("export", help="export a table/view as CSV (Power BI-ready)")
    export_p.add_argument("name", help=f"one of: {', '.join(analytics.export_names())}")
    export_p.add_argument("--out", help="write to this file instead of stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "serve":
        server.main(args.db, host=args.host, port=args.port)
        return 0

    conn = connect(args.db)
    try:
        init_db(conn)
        if args.command == "init":
            _print({"initialised": args.db})
        elif args.command == "seed":
            _print(seed(conn, force=args.force))
        elif args.command == "incidents":
            if args.action == "list":
                _print(incidents.list_incidents(
                    conn, status=args.status, severity=args.severity,
                    service_name=args.service, search=args.search,
                    breached_only=args.breached))
            elif args.action == "create":
                _print(incidents.create_incident(
                    conn, title=args.title, severity=args.severity,
                    description=args.description, category=args.category,
                    service_name=args.service, reporter=args.reporter,
                    assignee=args.assignee))
            elif args.action == "show":
                incident = incidents.get_incident(conn, args.id)
                if incident is None:
                    print(f"incident {args.id} not found", file=sys.stderr)
                    return 1
                _print(incident)
            elif args.action == "resolve":
                _print(incidents.resolve_incident(
                    conn, args.id, resolution=args.resolution, root_cause=args.root_cause))
        elif args.command == "escalate":
            _print({"escalations": incidents.apply_escalations(conn)})
        elif args.command == "health":
            if args.action == "check":
                _print(health.check_all(conn))
            elif args.action == "simulate":
                _print(health.simulate_failure(
                    conn, args.service, args.mode, open_incident=not args.no_incident))
            elif args.action == "recover":
                _print(health.recover(conn, args.service))
        elif args.command == "logs":
            _print(logs.search_logs(conn, query=args.query, level=args.level,
                                    service_name=args.service, limit=args.limit))
        elif args.command == "kb":
            _print(knowledge.search_articles(conn, query=args.query, category=args.category))
        elif args.command == "query":
            if args.list_queries or not args.name:
                _print(queries.list_queries())
            else:
                _print(queries.run_query(conn, args.name))
        elif args.command == "analytics":
            _print(analytics.summary(conn))
        elif args.command == "export":
            csv_text = analytics.export_csv(conn, args.name)
            if args.out:
                os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
                with open(args.out, "w", encoding="utf-8", newline="") as handle:
                    handle.write(csv_text)
                _print({"exported": args.name, "to": args.out,
                        "rows": csv_text.count("\n") - 1})
            else:
                sys.stdout.write(csv_text)
        return 0
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
