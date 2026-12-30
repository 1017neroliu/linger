"""只为已授权的新增发言提取候选。候选不是可注入的记忆。"""

import asyncio
import json
import re
import time
from fastapi import HTTPException
from memory import index
from recall import signature

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_candidates(
 mid INTEGER PRIMARY KEY,source TEXT NOT NULL,target TEXT NOT NULL,created REAL NOT NULL,
 state TEXT NOT NULL,attempts INTEGER DEFAULT 0,after REAL DEFAULT 0,proposal TEXT DEFAULT '');
CREATE TRIGGER IF NOT EXISTS forget_candidate AFTER INSERT ON excluded BEGIN
 DELETE FROM memory_candidates WHERE source=new.digest;
END;
CREATE TRIGGER IF NOT EXISTS remove_candidate AFTER DELETE ON messages BEGIN
 DELETE FROM memory_candidates WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS revise_candidate AFTER UPDATE OF content,role ON messages BEGIN
 DELETE FROM memory_candidates WHERE mid=old.id;
END;
"""


def binding(store):
    from core.model_roles import selected, target

    row = store.db.execute(
        "SELECT provider,target FROM model_roles WHERE role='extract'"
    ).fetchone()
    if (
        not row
        or selected(store, "mem") != row["provider"]
        or target(store, row["provider"]) != row["target"]
    ):
        return None
    return row["target"]


def enqueue(store, mid, sid, text):
    from discovery import has_sensitive

    key = binding(store)
    if not key:
        return
    if store.db.execute(
        "SELECT 1 FROM model_roles WHERE role='batch_extract' AND target=?", (key,)
    ).fetchone():
        from memory.summaries import safe

        if safe(store, text) and not text.startswith("/") and len(text.strip()) >= 4:
            store.db.execute(
                "INSERT OR IGNORE INTO memory_candidates(mid,source,target,created,state,after) VALUES(?,?,?,?,'待总结',?)",
                (
                    mid,
                    signature(f"会话 {sid} · 消息 {mid}", text),
                    key,
                    time.time(),
                    time.time() + 45,
                ),
            )
        return
    # 已有单条提取授权不可静默扩展为批量授权。
    if (
        not re.search(
            "我喜欢|我习惯|我偏好|我希望|以后|决定|我正在|我一直|我通常|我负责|我打算|计划|在研究",
            text,
        )
        or re.search("叫我|称呼|不要记|不用记|别记|这次|暂时|[?？]", text)
        or text.startswith("/")
        or has_sensitive(text)
        or store.clean(text) != text
    ):
        return
    store.db.execute(
        "INSERT OR IGNORE INTO memory_candidates(mid,source,target,created,state) VALUES(?,?,?,?,'排队')",
        (mid, signature(f"会话 {sid} · 消息 {mid}", text), key, time.time()),
    )


def valid(store, row):
    from discovery import has_sensitive

    r = store.db.execute(
        """SELECT m.content,m.sid FROM messages m WHERE m.id=? AND role='user'
        AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=m.sid) AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=m.sid)
        AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=m.sid AND archived=1)
        AND NOT EXISTS(SELECT 1 FROM excluded WHERE digest=?)""",
        (row["mid"], row["source"]),
    ).fetchone()
    return (
        r
        and not has_sensitive(r["content"])
        and store.clean(r["content"]) == r["content"]
        and signature(f"会话 {r['sid']} · 消息 {row['mid']}", r["content"])
        == row["source"]
    )


async def summarize_pending(store, key):
    from core import model_roles
    from memory import summaries

    if getattr(store, "summary_busy", False):
        return
    rows = store.rows(
        "SELECT * FROM memory_candidates WHERE target=? AND state='待总结' AND after<=? ORDER BY mid LIMIT 12",
        key,
        time.time(),
    )
    if not rows:
        return
    cfg = model_roles.settings(store)
    if not cfg["batch_extract"]:
        return
    index.sync(store)
    cache = {}
    batch = []
    for row in rows:
        if summaries.source(store, row["source"], cache):
            batch.append(row)
        else:
            store.db.execute(
                "DELETE FROM memory_candidates WHERE mid=? AND state='待总结'",
                (row["mid"],),
            )
    if not batch:
        return
    older = store.rows(
        "SELECT source FROM memory_candidates WHERE target=? AND state='已处理' AND created>? ORDER BY mid DESC LIMIT 12",
        key,
        time.time() - 14 * 86400,
    )
    refs = [r["source"] for r in batch] + [
        r["source"] for r in older if summaries.source(store, r["source"], cache)
    ]
    try:
        await summaries.generate(
            store,
            summaries.Review(revision=cfg["revision"], sources=refs, consent=True),
            automatic=True,
        )
    except (HTTPException, ValueError, OSError, TypeError, KeyError):
        for row in batch:
            store.db.execute(
                "UPDATE memory_candidates SET attempts=attempts+1,after=?,state=CASE WHEN attempts>=2 THEN '总结失败' ELSE '待总结' END WHERE mid=? AND state='待总结' AND target=?",
                (time.time() + 60 * 2 ** row["attempts"], row["mid"], key),
            )
        return
    store.db.executemany(
        "UPDATE memory_candidates SET state='已处理' WHERE mid=? AND state='待总结' AND target=?",
        [(r["mid"], key) for r in batch],
    )


async def tick(store):
    from core import model_roles as roles

    key = binding(store)
    if not key:
        return
    await summarize_pending(store, key)
    row = store.db.execute(
        "SELECT * FROM memory_candidates WHERE target=? AND state='排队' AND after<=? ORDER BY mid LIMIT 1",
        (key, time.time()),
    ).fetchone()
    if not row:
        return
    if not valid(store, row):
        store.db.execute("DELETE FROM memory_candidates WHERE mid=?", (row["mid"],))
        return
    try:
        result = await roles.extract(
            store,
            roles.Extraction(
                source=row["source"],
                revision=roles.settings(store)["revision"],
                consent=True,
            ),
        )
    except (HTTPException, ValueError, OSError, TypeError, KeyError):
        if binding(store) == key:
            store.db.execute(
                "UPDATE memory_candidates SET attempts=attempts+1,after=?,state=CASE WHEN attempts>=2 THEN '失败' ELSE '排队' END WHERE mid=? AND state='排队'",
                (time.time() + 60 * (2 ** row["attempts"]), row["mid"]),
            )
        return
    if binding(store) != key or not valid(store, row):
        return
    from discovery import has_sensitive

    if result["kind"] == "不适合登记" or has_sensitive(*result.values()):
        store.db.execute("DELETE FROM memory_candidates WHERE mid=?", (row["mid"],))
        return
    store.db.execute(
        "UPDATE memory_candidates SET state='候选',proposal=? WHERE mid=? AND target=? AND state='排队'",
        (json.dumps(result, ensure_ascii=False), row["mid"], key),
    )


async def maintain(store):
    while True:
        try:
            await tick(store)
            from runtime import success
            success()
        except Exception as exc:
            store.audit(None, "记忆提取异常", type(exc).__name__)
        await asyncio.sleep(5)


def routes(app, store):
    @app.get("/api/memory/candidates")
    async def listing():
        rows = store.rows(
            "SELECT * FROM memory_candidates WHERE state IN ('候选','失败') ORDER BY mid DESC LIMIT 80"
        )
        return [
            dict(
                mid=r["mid"],
                state=r["state"],
                created=r["created"],
                source=r["source"],
                attempts=r["attempts"],
                confidence="模型推断，未经确认",
                proposal=json.loads(r["proposal"] or "{}"),
                text=index.evidence(store, [r["source"]])[0]["内容"],
            )
            for r in rows
            if valid(store, r)
        ]

    @app.post("/api/memory/candidates/{mid}/{action}")
    async def change(mid: int, action: str):
        row = store.db.execute(
            "SELECT * FROM memory_candidates WHERE mid=?", (mid,)
        ).fetchone()
        if not row or not valid(store, row):
            raise HTTPException(409, "依据已变化")
        if (
            action == "retry"
            and row["state"] == "失败"
            and binding(store) == row["target"]
        ):
            store.db.execute(
                "UPDATE memory_candidates SET state='排队',attempts=0,after=0 WHERE mid=?",
                (mid,),
            )
        elif action == "reject" and row["state"] in ("候选", "失败"):
            store.db.execute(
                "UPDATE memory_candidates SET state='已拒绝',proposal='' WHERE mid=?",
                (mid,),
            )
        else:
            raise HTTPException(409, "候选已变化或未启用原记忆模型")
        store.audit(None, "记忆候选", action)
        return True
