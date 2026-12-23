"""本机获批动作的回执。操作号只能在服务端生成，不能代替审批。"""

import hashlib
import json
import secrets
import time
from fastapi import HTTPException

SCHEMA = """CREATE TABLE IF NOT EXISTS action_receipts(
 id TEXT PRIMARY KEY,sid INTEGER,kind TEXT,fingerprint TEXT,stamp REAL,
 state TEXT,receipt TEXT,filename TEXT,expected TEXT);"""


def operation_id():
    return secrets.token_hex(16)


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def begin(db, ident, sid, kind, args):
    key = fingerprint([sid, kind, args])
    row = db.execute("SELECT * FROM action_receipts WHERE id=?", (ident,)).fetchone()
    if row:
        if row["fingerprint"] != key:
            raise ValueError("操作号对应的输入已变化")
        if row["state"] != "完成":
            raise ValueError("写入结果待核，请在操作记录中核对文件")
        return row["receipt"]
    name = expected = None
    if kind == "write":
        name = args["name"]
        expected = hashlib.sha256(args["content"].encode()).hexdigest()
    db.execute(
        "INSERT INTO action_receipts VALUES(?,?,?,?,?,'待核','',?,?)",
        (ident, sid, kind, key, time.time(), name, expected),
    )
    return None


def finish(db, ident, result):
    if not db.execute(
        "UPDATE action_receipts SET state='完成',receipt=? WHERE id=? AND state='待核'",
        (result, ident),
    ).rowcount:
        raise ValueError("回执已变化，请核对操作记录")
    return result


def apply(db, ident, sid, kind, args, perform):
    if db.in_transaction:
        raise ValueError("操作需要独立事务")
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = begin(db, ident, sid, kind, args)
        if previous is not None:
            return previous
        return finish(db, ident, perform())


async def write(store, ident, sid, args, execute):
    # SQLite 和文件系统无法共同提交，先持久化不确定状态，不重放未知写入。
    if store.db.in_transaction:
        raise ValueError("文件回执需要独立提交")
    previous = begin(store.db, ident, sid, "write", args)
    if previous is not None:
        return previous
    result = store.clean(await execute(store, "write", args))
    return finish(store.db, ident, result)


def check_file(store, ident):
    from tools import file_path

    row = store.db.execute(
        "SELECT filename,expected FROM action_receipts WHERE id=? AND kind='write'",
        (ident,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "未找到文件回执")
    try:
        path = file_path(store, row["filename"])
        with path.open("rb") as f:
            actual = hashlib.sha256(f.read(48001)).hexdigest()
    except (ValueError, OSError):
        return "文件不存在或无法安全读取，未修改文件"
    return (
        "当前内容与批准稿一致，无法据此确认写入者"
        if actual == row["expected"]
        else "当前内容与批准稿不同，未修改文件"
    )


def routes(app, store):
    @app.get("/api/action-receipts")
    async def history():
        rows = store.rows(
            "SELECT id,sid,kind,stamp,state,receipt,filename FROM action_receipts ORDER BY rowid DESC LIMIT 100"
        )
        for r in rows:
            r["receipt"] = store.clean(r["receipt"])
            r["filename"] = store.clean(r["filename"] or "")
        return rows

    @app.get("/api/action-receipts/{ident}/check")
    async def verify(ident: str):
        return dict(message=check_file(store, ident))
