"""持续研究版本的输入清单。只保留标识和摘要指纹，不复制网页正文。"""

import hashlib
import re
import json
import time
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_reviews(
 key TEXT PRIMARY KEY, action TEXT, until REAL, revision INTEGER, stamp REAL);
CREATE TABLE IF NOT EXISTS report_inputs(
 draft INTEGER, revision INTEGER, flow INTEGER, seq INTEGER, source TEXT, digest TEXT,
 observed REAL, mentioned INTEGER, PRIMARY KEY(draft,revision,source));
CREATE INDEX IF NOT EXISTS report_source ON report_inputs(source,observed);
"""
TABLES = {"report_inputs", "source_reviews"}


def resource(draft, revision):
    return f"linger://artifact/{draft}/version/{revision}"


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def record(db, w, seq, revision, body, pages, observed, prior):
    entries = [
        (
            url,
            digest(text),
            observed[url],
            int(
                bool(
                    re.search(re.escape(url) + r"(?=$|[\s\])}>，。；、！？）】])", body)
                )
            ),
        )
        for url, text in pages.items()
    ]
    entries.extend(
        (resource(w["draft"], r["revision"]), digest(r["body"][:1200]), None, 0)
        for r in prior
    )
    db.executemany(
        "INSERT INTO report_inputs VALUES(?,?,?,?,?,?,?,?)",
        [(w["draft"], revision, w["id"], seq, *entry) for entry in entries],
    )


def visible(store, *, draft=None, source=None):
    sql = """SELECT i.*,d.title FROM report_inputs i JOIN workflows w ON w.id=i.flow AND w.draft=i.draft
        JOIN drafts d ON d.id=i.draft JOIN versions v ON v.draft=i.draft AND v.revision=i.revision
        LEFT JOIN session_flags f ON f.sid=w.sid WHERE coalesce(f.archived,0)=0 AND w.state!='取消' """
    args = []
    if draft is not None:
        sql += " AND i.draft=?"
        args.append(draft)
    if source is not None:
        sql += " AND i.source=?"
        args.append(source)
    return store.rows(sql + " ORDER BY i.observed DESC,i.rowid DESC", *args)


def versions(store, draft):
    rows = store.rows(
        "SELECT * FROM versions WHERE draft=? ORDER BY revision DESC", draft
    )
    by_version = {r["revision"]: r for r in rows}
    latest = {}
    for entry in visible(store, draft=draft):
        key = entry["source"]
        if entry["observed"] is not None:
            if key not in latest:
                latest[key] = visible(store, source=key)[0]["digest"]
            entry["changed"] = entry["digest"] != latest[key]
        entry["source"] = store.clean(key)
        by_version[entry["revision"]].setdefault("inputs", []).append(entry)
    return rows


class Review(BaseModel):
    key: str
    snapshot: str
    action: Literal["已核对", "忽略", "稍后", "恢复"]


def reviews(store):
    groups = {}
    for row in visible(store):
        if row["observed"] is not None:
            groups.setdefault(row["source"], []).append(row)
    decisions = {r["key"]: r for r in store.rows("SELECT * FROM source_reviews")}
    cards = []
    now = time.time()
    for url, rows in groups.items():
        latest = rows[0]
        affected = [r for r in rows if r["digest"] != latest["digest"]]
        if not affected:
            continue
        key = digest(url + "\n" + latest["digest"])
        decision = decisions.get(key, {})
        action = decision.get("action", "待核对")
        if action == "稍后" and decision["until"] <= now:
            action = "待核对"
        snapshot = digest(
            json.dumps(
                [
                    key,
                    decision.get("revision", 0),
                    action,
                    [(r["draft"], r["revision"], r["digest"]) for r in rows],
                ]
            )
        )
        cards.append(
            dict(
                key=key,
                snapshot=snapshot,
                source=store.clean(url),
                observed=latest["observed"],
                state=action,
                actions=["已核对", "稍后", "忽略"] if action == "待核对" else ["恢复"],
                affected=[
                    dict(
                        draft=r["draft"],
                        revision=r["revision"],
                        title=store.clean(r["title"]),
                        mentioned=bool(r["mentioned"]),
                    )
                    for r in affected
                ],
            )
        )
    return cards


def decide(store, req):
    with store.db as db:
        db.execute("BEGIN IMMEDIATE")
        card = next((c for c in reviews(store) if c["key"] == req.key), None)
        if (
            not card
            or req.snapshot != card["snapshot"]
            or req.action not in card["actions"]
        ):
            raise HTTPException(409, "来源或处理状态已变化，请重新核对")
        now = time.time()
        action = "待核对" if req.action == "恢复" else req.action
        db.execute(
            """INSERT INTO source_reviews VALUES(?,?,?,1,?) ON CONFLICT(key) DO UPDATE SET
          action=excluded.action,until=excluded.until,revision=revision+1,stamp=excluded.stamp""",
            (req.key, action, now + 3600 if action == "稍后" else 0, now),
        )
        store.audit(None, "研究来源核对", req.action)
    messages = {
        "恢复": "已恢复待核对",
        "稍后": "已延后 1 小时",
        "忽略": "已忽略",
        "已核对": "已核对",
    }
    return dict(receipt=messages[req.action])


def routes(app, store):
    @app.get("/api/source-reviews")
    async def listing():
        return reviews(store)

    @app.post("/api/source-reviews")
    async def change(req: Review):
        return decide(store, req)
