"""项目进展按消息边界生成，所有展示都重新核对项目授权和归档状态。"""

import re
import time
from datetime import datetime
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_turns(mid INTEGER PRIMARY KEY,sid INTEGER,project TEXT,state TEXT,checks INTEGER DEFAULT 0,failed INTEGER DEFAULT 0,finished REAL);
CREATE INDEX IF NOT EXISTS project_turns_latest ON project_turns(project,finished);
CREATE TABLE IF NOT EXISTS project_checks(id INTEGER PRIMARY KEY,mid INTEGER,kind TEXT,failed INTEGER,summary TEXT);
CREATE INDEX IF NOT EXISTS project_check_turn ON project_checks(mid);
CREATE TABLE IF NOT EXISTS project_notes(mid INTEGER PRIMARY KEY,decision TEXT,next_step TEXT,revision INTEGER);
CREATE TABLE IF NOT EXISTS attention_feedback(key TEXT PRIMARY KEY,kind TEXT,stamp REAL);
CREATE TABLE IF NOT EXISTS attention(key TEXT PRIMARY KEY,until REAL,choice TEXT);
"""
TABLES = {
    "project_checks",
    "attention_feedback",
    "project_turns",
    "project_notes",
    "attention",
}


def projects(store):
    from pi_bridge.workspace import projects as authorized

    return authorized(store.root)


def begin(run):
    if not run.project_key:
        return None
    row = run.store.db.execute(
        "SELECT max(id) FROM messages WHERE sid=? AND role='user'", (run.sid,)
    ).fetchone()
    if not row[0]:
        return None
    run.store.db.execute(
        "INSERT INTO project_turns(mid,sid,project,state) VALUES(?,?,?,'运行中')",
        (row[0], run.sid, run.project_key),
    )
    return row[0]


def record_check(run, failed, command="", result=None):
    if run.turn:
        kind = "命令"
        if re.search(r"\bpytest\b|\bunittest\b|npm (?:run )?test\b", command):
            kind = "测试"
        elif command.startswith("git "):
            kind = "Git 查看"
        elif "compileall" in command or "--check" in command:
            kind = "语法检查"
        summary = ""
        if kind == "测试" and isinstance(result, dict):
            text = "\n".join(
                str(part.get("text", ""))
                for part in result.get("content", [])
                if isinstance(part, dict)
            )
            # 只提取计数，不留终端输出，避免带入源码、路径及环境配置。
            counts = re.findall(
                r"\b\d{1,7} (?:passed|failed|skipped|errors?|xfailed|xpassed)\b",
                text[-1200:],
            )
            summary = ", ".join(counts[-6:])
        run.store.db.execute(
            "INSERT INTO project_checks(mid,kind,failed,summary) VALUES(?,?,?,?)",
            (run.turn, kind, int(failed), summary),
        )
        run.store.db.execute(
            "UPDATE project_turns SET checks=checks+1,failed=failed+? WHERE mid=?",
            (int(failed), run.turn),
        )


def messages(store, sid, mid):
    return store.rows(
        """SELECT id,role,content FROM messages WHERE sid=? AND id>=? AND id<coalesce((SELECT min(id) FROM messages WHERE sid=? AND id>? AND role='user'),9223372036854775807) ORDER BY id""",
        sid,
        mid,
        sid,
        mid,
    )


def finish(run):
    if not run.turn:
        return
    rows = messages(run.store, run.sid, run.turn)
    state = "已返回"
    if any(
        r["role"] == "notice" and ("拒绝" in r["content"] or "休息" in r["content"])
        for r in rows
    ):
        run.store.db.execute(
            "UPDATE project_turns SET state='已停止',finished=? WHERE mid=?",
            (time.time(), run.turn),
        )
        return
    if any(r["role"] in ("error", "partial", "notice") for r in rows) or not any(
        r["role"] == "assistant" for r in rows
    ):
        state = "待核对"
    run.store.db.execute(
        "UPDATE project_turns SET state=?,finished=? WHERE mid=?",
        (state, time.time(), run.turn),
    )


def timeline(store, key, limit=30):
    path = projects(store).get(key)
    if not path:
        raise HTTPException(403, "项目不可用")
    rows = store.rows(
        """SELECT m.id mid,m.sid,m.content goal,t.created,coalesce(r.state,'历史记录') state,r.checks,r.failed,r.finished,n.decision,n.next_step,coalesce(n.revision,0) revision
    FROM pi_sessions p JOIN messages m ON m.sid=p.sid LEFT JOIN message_time t ON t.id=m.id
    LEFT JOIN project_turns r ON r.mid=m.id LEFT JOIN project_notes n ON n.mid=m.id
    WHERE p.project=? AND m.role='user' AND NOT EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=m.sid AND f.archived=1)
    ORDER BY m.id DESC LIMIT ?""",
        key,
        limit,
    )
    for row in rows:
        events = messages(store, row["sid"], row["mid"])
        from core.conversation import parent

        row["sid"] = parent(store.db, row["sid"])
        row["checks_detail"] = store.rows(
            "SELECT kind,failed,summary FROM project_checks WHERE mid=? ORDER BY id",
            row["mid"],
        )
        row["goal"] = store.clean(row["goal"])[:300]
        row["files"] = [
            store.clean(e["content"].removeprefix("Pi · 已写入 "))
            for e in events
            if e["role"] == "tool" and e["content"].startswith("Pi · 已写入 ")
        ]
        row["summary"] = next(
            (
                store.clean(e["content"])[:450]
                for e in reversed(events)
                if e["role"] == "assistant"
            ),
            "",
        )
        # 从模型的原答中摘录，不据此判定任务完成或主动执行。
        row["suggestion"] = next(
            (
                line.strip(" -#*")[:200]
                for line in row["summary"].splitlines()
                if re.search("待办|下一步|尚未|遗留|未验证", line)
            ),
            "",
        )
        row["project"] = key
        row["name"] = path.name
    return rows


class Note(BaseModel):
    decision: str = Field(default="", max_length=400)
    next_step: str = Field(default="", max_length=400)
    revision: int = Field(ge=0)


class Choice(BaseModel):
    key: str = Field(max_length=120)
    action: Literal["稍后", "忽略", "完成", "恢复", "暂停项目"]


def quiet(store, stamp):
    r = store.rows("SELECT * FROM rhythm WHERE id=1")[0]
    now = datetime.fromtimestamp(stamp)
    return (
        not r["cap"]
        or (now.hour - r["start"]) % 24 < (r["end"] - r["start"]) % 24
        or (r["day"] == now.date().isoformat() and r["count"] >= r["cap"])
        or stamp - r["last"] < 300
    )


def candidates(store, stamp):
    from core.experience import paused

    muted = {
        r["key"] for r in store.rows("SELECT key FROM attention WHERE until>?", stamp)
    }
    cards = []

    def put(key, sid, title, reason, kind, priority, project=""):
        from core.conversation import parent

        sid = parent(store.db, sid)
        if key in muted or paused(store, sid) or ("project:" + project) in muted:
            return
        if store.rows("SELECT 1 FROM session_flags WHERE sid=? AND archived=1", sid):
            return
        cards.append(
            dict(
                key=key,
                sid=sid,
                title=store.clean(title)[:110],
                reason=reason,
                kind=kind,
                priority=priority,
                project=project,
            )
        )

    for w in store.rows(
        "SELECT * FROM workflows WHERE state IN ('待核','待验收') ORDER BY id DESC LIMIT 12"
    ):
        put(
            f"research:{w['id']}:{w['revision']}",
            w["sid"],
            w["goal"],
            "研究中断，重试前请核对结果和费用"
            if w["state"] == "待核"
            else "终稿已生成，等待你的验收",
            "研究",
            3,
        )
    for e in store.rows(
        """SELECT e.scope,e.sid,m.content FROM execution_runs e JOIN messages m ON m.id=e.goal_mid AND m.role='user' WHERE e.state IN ('未完成','部分完成','中断待核') AND NOT EXISTS(SELECT 1 FROM execution_links l WHERE l.parent=e.scope) ORDER BY e.rowid DESC LIMIT 12"""
    ):
        put(
            "execution:" + e["scope"],
            e["sid"],
            e["content"],
            "上次执行还有未完成步骤，请先看实际回执",
            "执行",
            2,
        )
    for key, path in projects(store).items():
        if "project:" + key in muted:
            continue
        row = store.db.execute(
            """SELECT r.*,n.next_step,coalesce(n.revision,0) revision FROM project_turns r JOIN pi_sessions p ON r.sid=p.sid AND r.project=p.project LEFT JOIN project_notes n ON n.mid=r.mid WHERE r.project=? AND NOT EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=r.sid AND f.archived=1) ORDER BY r.mid DESC LIMIT 1""",
            (key,),
        ).fetchone()
        if (
            not row
            or row["state"] in ("运行中", "已停止")
            or not row["finished"]
            or stamp - row["finished"] < 900
        ):
            continue
        if row["revision"] and not row["next_step"]:
            continue
        if row["next_step"] or row["state"] == "待核对" or row["failed"]:
            put(
                f"turn:{row['mid']}:{row['revision']}",
                row["sid"],
                path.name + " · " + (row["next_step"] or "核对上次执行结果"),
                "你记录了下一步"
                if row["next_step"]
                else "上次项目任务有失败或中断记录",
                "项目",
                1,
                key,
            )
    return sorted(cards, key=lambda c: -c["priority"])


def cooling(store, stamp):
    # 一周内主动忽略同类建议至少两次，首页该类冷却两天，不改变真实任务状态。
    return {
        r["kind"]: r["latest"] + 172800
        for r in store.rows(
            "SELECT kind,max(stamp) latest FROM attention_feedback WHERE stamp>? GROUP BY kind HAVING count(*)>=2",
            stamp - 7 * 86400,
        )
        if r["latest"] + 172800 > stamp
    }


def suggestion(store):
    stamp = time.time()
    if quiet(store, stamp):
        return None
    blocked = cooling(store, stamp)
    return next((c for c in candidates(store, stamp) if c["kind"] not in blocked), None)


def routes(app, store):
    @app.get("/api/projects/{key}/timeline")
    async def recent(key: str):
        return timeline(store, key)

    @app.post("/api/projects/{key}/timeline/{mid}")
    async def save(key: str, mid: int, n: Note):
        old = next((r for r in timeline(store, key) if r["mid"] == mid), None)
        if not old or old["revision"] != n.revision or old["state"] == "运行中":
            raise HTTPException(409, "项目进度已变化，请重新打开")
        if any(store.clean(v) != v for v in [n.decision, n.next_step]):
            raise HTTPException(400, "请移除敏感信息")
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT OR REPLACE INTO project_notes VALUES(?,?,?,?)",
                (mid, n.decision.strip(), n.next_step.strip(), n.revision + 1),
            )
            if old["state"] == "历史记录" and not old["revision"]:
                db.execute(
                    "INSERT INTO project_turns(mid,sid,project,state,finished) VALUES(?,?,?,'历史记录',?)",
                    (
                        mid,
                        store.db.execute(
                            "SELECT sid FROM messages WHERE id=?", (mid,)
                        ).fetchone()[0],
                        key,
                        time.time(),
                    ),
                )
            store.audit(old["sid"], "项目进度", "更新决定与下一步")
        return True

    @app.get("/api/attention")
    async def status():
        now = time.time()
        return dict(
            quiet=quiet(store, now),
            cooling=cooling(store, now),
            items=candidates(store, now),
            muted=store.rows("SELECT * FROM attention WHERE until>?", now),
        )

    @app.post("/api/attention")
    async def act(req: Choice):
        if req.action == "恢复":
            store.db.execute("DELETE FROM attention WHERE key=?", (req.key,))
            store.db.execute("DELETE FROM attention_feedback WHERE key=?", (req.key,))
            return True
        stamp = time.time()
        item = next((x for x in candidates(store, stamp) if x["key"] == req.key), None)
        if not item:
            raise HTTPException(409, "建议已变化，请刷新")
        key = req.key
        if req.action == "暂停项目":
            if not item["project"]:
                raise HTTPException(400, "只适用于项目")
            key = "project:" + item["project"]
        until = (
            stamp
            + {
                "稍后": 3600,
                "忽略": 7 * 86400,
                "完成": 3650 * 86400,
                "暂停项目": 86400,
            }[req.action]
        )
        store.db.execute(
            "INSERT OR REPLACE INTO attention VALUES(?,?,?)", (key, until, req.action)
        )
        if req.action == "忽略":
            store.db.execute(
                "DELETE FROM attention_feedback WHERE stamp<?", (stamp - 7 * 86400,)
            )
            store.db.execute(
                "INSERT OR REPLACE INTO attention_feedback VALUES(?,?,?)",
                (key, item["kind"], stamp),
            )
        store.audit(item["sid"], "接续建议", req.action)
        return True
