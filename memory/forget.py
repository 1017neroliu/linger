"""按用户选中的历史发言执行逻辑删除。只处理可核实的直接引用。"""

import json
import secrets
import time
from fastapi import HTTPException
from pydantic import BaseModel, Field
from memory import index
from recall import signature

SCHEMA = """CREATE TABLE IF NOT EXISTS memory_removed(digest TEXT PRIMARY KEY,mid INTEGER,sid INTEGER);"""


class Source(BaseModel):
    digest: str = Field(pattern="^[0-9a-f]{64}$")


class Confirm(BaseModel):
    token: str = Field(min_length=32, max_length=80)


def inspect(store, mid, sid, digest):
    row = store.db.execute(
        "SELECT content FROM messages WHERE id=? AND sid=? AND role='user'", (mid, sid)
    ).fetchone()
    if not row or signature(f"会话 {sid} · 消息 {mid}", store.clean(row[0])) != digest:
        return None
    affected = []
    for r in store.rows("SELECT id,evidence FROM discovery_interests"):
        if any(
            e.get("mid") == mid and e.get("sid") == sid
            for e in json.loads(r["evidence"])
        ):
            affected.append((r["id"], r["evidence"]))
    return dict(
        mid=mid,
        sid=sid,
        digest=digest,
        original=row[0],
        affected=affected,
        links=[
            r[0]
            for r in store.db.execute(
                "SELECT id FROM knowledge_links WHERE source=? ORDER BY id", (digest,)
            )
        ],
        facts=[
            r[0]
            for r in store.db.execute(
                "SELECT id FROM memory_facts WHERE source=? ORDER BY id", (digest,)
            )
        ],
    )


def erase(store, impact):
    db = store.db
    mid, sid, digest = impact["mid"], impact["sid"], impact["digest"]
    # 保留消息 ID，防止重新分配后附件、反馈等引用指向新发言。
    db.execute(
        "UPDATE messages SET content='[已删除]',role='notice' WHERE id=? AND sid=?",
        (mid, sid),
    )
    db.execute(
        "UPDATE sessions SET title='已清理的对话' WHERE id=? AND title=?",
        (sid, impact["original"][:28]),
    )
    exclude_source(store, digest, mid=mid, sid=sid)
    db.execute("INSERT OR IGNORE INTO memory_removed VALUES(?,?,?)", (digest, mid, sid))
    db.execute("DELETE FROM preferences WHERE source=?", (f"m{mid}",))
    db.execute("DELETE FROM topic_pause WHERE mid=?", (mid,))
    db.execute("DELETE FROM progress_entries WHERE mid=?", (mid,))
    store.audit(sid, "删除历史发言", "已移除直接检索与事实引用")


def replay(store, ledger):
    for digest, mid, sid in ledger:
        impact = inspect(store, mid, sid, digest)
        if impact:
            erase(store, impact)
        else:
            store.db.execute(
                "INSERT OR IGNORE INTO memory_removed VALUES(?,?,?)", (digest, mid, sid)
            )


def routes(app, store, active):
    pending = {}

    @app.post("/api/memory/preview")
    async def preview(source: Source):
        await index.drain(store)
        row = store.db.execute(
            "SELECT mid FROM recall_docs WHERE digest=?", (source.digest,)
        ).fetchone()
        if not row or not row[0]:
            raise HTTPException(409, "历史发言不可用，请重新检索")
        sid = store.db.execute(
            "SELECT sid FROM messages WHERE id=?", (row[0],)
        ).fetchone()[0]
        impact = inspect(store, row[0], sid, source.digest)
        if not impact:
            raise HTTPException(409, "历史发言已变化")
        now = time.monotonic()
        for key in list(pending):
            if pending[key][0] < now or len(pending) >= 16:
                pending.pop(key)
        token = secrets.token_urlsafe()
        pending[token] = (now + 60, impact)
        return dict(
            token=token,
            sid=sid,
            facts=len(impact["facts"]),
            links=len(impact["links"]),
            interests=len(impact["affected"]),
        )

    @app.post("/api/memory/forget")
    async def forget(req: Confirm):
        expires, impact = pending.pop(req.token, (0, None))
        if not impact or expires < time.monotonic() or active:
            raise HTTPException(409, "确认已失效或有对话正在运行，请稍后重新核对")
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            if inspect(store, impact["mid"], impact["sid"], impact["digest"]) != impact:
                raise HTTPException(409, "内容或关联已变化，请重新核对")
            erase(store, impact)
        return True


def exclude_source(
    store, digest, *, mid=None, sid=None, file=None, body=None, replaced=False
):
    """调用者持有短写事务。先找出派生证据，随后由 excluded 触发器失效索引。"""
    db = store.db
    labels = {
        f"已保存总结 #{ident} · 版本 {version}"
        for ident, version in db.execute(
            "SELECT id,version FROM memory_summaries WHERE instr(refs,?)>0", (digest,)
        )
    }
    if mid:
        db.execute("DELETE FROM progress_entries WHERE mid=?", (mid,))
        db.execute(
            "UPDATE preferences SET enabled=0,revision=revision+1 WHERE enabled=1 AND source=?",
            (f"m{mid}",),
        )
    if file and body and not replaced:
        db.execute("INSERT OR IGNORE INTO excluded VALUES(?)", (signature(file, body),))
    inserted = db.execute(
        "INSERT OR IGNORE INTO excluded VALUES(?)", (digest,)
    ).rowcount
    if replaced and inserted:
        # 编辑已移除原文。触发清理后保留用户显式恢复原文的能力。
        db.execute("DELETE FROM excluded WHERE digest=?", (digest,))
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='discovery_interests'"
    ).fetchone():
        return

    def derived(item):
        return not item.get("manual") and (
            item.get("digest") == digest
            or item.get("source") in labels
            or (mid and item.get("mid") == mid and item.get("sid") == sid)
            or (file and item.get("source") == file and item.get("quote", "") in body)
        )

    for ident, raw in db.execute(
        "SELECT id,evidence FROM discovery_interests WHERE evidence IS NOT NULL"
    ):
        old = json.loads(raw)
        kept = [item for item in old if not derived(item)]
        if kept == old:
            continue
        db.execute(
            """UPDATE discovery_interests SET evidence=?,mentions=?,status=CASE
            WHEN ?=0 AND status IN ('active','pending') THEN 'removed' ELSE status END WHERE id=?""",
            (json.dumps(kept, ensure_ascii=False), len(kept), len(kept), ident),
        )
        db.execute(
            "UPDATE discovery_cards SET status='expired',reason_quote='' WHERE interest=?",
            (ident,),
        )
