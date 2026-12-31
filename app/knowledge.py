"""Knowledge base: searchable runbook-style articles linked to incident categories."""
from __future__ import annotations

import sqlite3

from .db import iso, rows_to_dicts, utcnow


def create_article(conn: sqlite3.Connection, *, title: str, body: str = "",
                   category: str = "application", tags: str = "") -> dict:
    if not title.strip():
        raise ValueError("title is required")
    now = iso(utcnow())
    cur = conn.execute(
        "INSERT INTO kb_articles(title, category, body, tags, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?)", (title.strip(), category, body, tags, now, now),
    )
    conn.commit()
    return get_article(conn, cur.lastrowid)


def get_article(conn: sqlite3.Connection, article_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM kb_articles WHERE id = ?", (article_id,)).fetchone()
    return dict(row) if row else None


def search_articles(conn: sqlite3.Connection, *, query: str | None = None,
                    category: str | None = None) -> list[dict]:
    sql = "SELECT * FROM kb_articles WHERE 1=1"
    params: list = []
    if query:
        sql += " AND (title LIKE ? OR body LIKE ? OR tags LIKE ?)"
        params += [f"%{query}%"] * 3
    if category:
        sql += " AND category = ?"; params.append(category)
    sql += " ORDER BY category, title"
    return rows_to_dicts(conn.execute(sql, params))


def articles_for_incident(conn: sqlite3.Connection, incident: dict) -> list[dict]:
    """Suggest articles by the incident's category, then by title keywords."""
    by_category = search_articles(conn, category=incident.get("category"))
    seen = {a["id"] for a in by_category}
    extra = []
    for word in (incident.get("title") or "").split():
        if len(word) < 5:
            continue
        for article in search_articles(conn, query=word.strip(".,:")):
            if article["id"] not in seen:
                seen.add(article["id"])
                extra.append(article)
    return by_category + extra
