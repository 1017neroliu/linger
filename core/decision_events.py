"""审批解释仅供本机查询。事件号没有执行权限，清理不触碰业务回执。"""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import json
import logging
import re
import secrets
import sqlite3
import time

from pydantic import BaseModel, StrictBool

KEEP = 7 * 86400
MIGRATION = (
    "CREATE TABLE decision_settings(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL)",
    "INSERT INTO decision_settings VALUES(1,1)",
    """CREATE TABLE decision_events(
        event_id TEXT PRIMARY KEY, sid INTEGER NOT NULL, branch_sid INTEGER NOT NULL,
        mid INTEGER NOT NULL, task_id TEXT, capability_id TEXT NOT NULL, tool TEXT NOT NULL,
        reason_code TEXT NOT NULL, reason TEXT NOT NULL, quick_reads INTEGER,
        rule_version INTEGER NOT NULL, stamp REAL NOT NULL, state TEXT NOT NULL,
        decided_at REAL, started_at REAL, finished_at REAL, receipt_id TEXT)""",
    "CREATE INDEX decision_recent ON decision_events(sid,stamp DESC)",
    "CREATE INDEX decision_expiry ON decision_events(stamp)",
    "CREATE INDEX decision_message ON decision_events(mid)",
    "CREATE TABLE decision_sources(event_id TEXT,digest TEXT,PRIMARY KEY(digest,event_id))",
    "CREATE INDEX decision_source_event ON decision_sources(event_id)",
)
# 初次建库时，消息与排除表在版本迁移之后才创建。
TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS decision_unlink AFTER DELETE ON decision_events BEGIN
 DELETE FROM decision_sources WHERE event_id=old.event_id;
END;
CREATE TRIGGER IF NOT EXISTS decision_forget AFTER INSERT ON excluded BEGIN
 DELETE FROM decision_events WHERE event_id IN (SELECT event_id FROM decision_sources WHERE digest=new.digest);
END;
CREATE TRIGGER IF NOT EXISTS decision_remove AFTER DELETE ON messages BEGIN
 DELETE FROM decision_events WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS decision_edit AFTER UPDATE OF role,content,sid ON messages
 WHEN old.role IN ('user','path_question') AND (new.content!=old.content OR new.role!=old.role OR new.sid!=old.sid) BEGIN
 DELETE FROM decision_events WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS decision_remove_session AFTER DELETE ON sessions BEGIN
 DELETE FROM decision_events WHERE sid=old.id OR branch_sid=old.id;
END;
"""


def diagnostic(fn):
    """诊断故障不能改变审批、执行或事务提交的结果。"""

    @wraps(fn)
    def guarded(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            logging.getLogger(__name__).warning("审批诊断失败 %s", type(exc).__name__)

    return guarded


@diagnostic
def prune(store):
    store.db.execute(
        "DELETE FROM decision_events WHERE stamp<=?", (time.time() - KEEP,)
    )


@diagnostic
def restart(store):
    """仅持有服务目录锁的启动方调用，独立打开 Store 不会撤销线上审批。"""
    prune(store)
    store.db.execute(
        """UPDATE decision_events SET finished_at=?,
        state=CASE state WHEN 'running' THEN 'unknown' ELSE 'expired' END
        WHERE state IN ('pending','approved','running')""",
        (time.time(),),
    )


def recent(store, sid, *, event_id=None):
    """可见会话内按 stamp 倒序。默认只含普通对话和当前项目，点选可定位同会话历史卡。

    返回 list[dict]，键与 decision_events 列一致。quick_reads 为 bool 或 None。
    state 为 pending/approved/rejected/expired/cancelled/running/completed/failed/
    unknown/queued/partial。时间均为 Unix 秒，未发生的阶段与无回执均为 None。
    """
    try:
        rows = store.rows(
            """SELECT e.* FROM decision_events e
            JOIN sessions s ON s.id=e.sid JOIN sessions b ON b.id=e.branch_sid
            JOIN messages m ON m.id=e.mid AND m.sid=e.branch_sid
            WHERE e.sid=? AND e.stamp>? AND (e.event_id=? OR ? IS NULL)
            AND (e.branch_sid=e.sid OR EXISTS(
                SELECT 1 FROM conversation_projects p LEFT JOIN conversation_focus f ON f.parent=p.parent
                WHERE p.parent=e.sid AND p.child=e.branch_sid AND (? IS NOT NULL OR f.child=p.child)))
            ORDER BY e.stamp DESC,e.rowid DESC""",
            sid,
            time.time() - KEEP,
            event_id,
            event_id,
            event_id,
        )
    except (sqlite3.Error, OverflowError):
        return []
    for row in rows:
        # 持续写入失败时，库中的 pending 可能已经没有对应的待决请求。
        if row["state"] == "pending" and row["event_id"] not in store.pending_decisions:
            row["state"] = "unknown"
        if row["quick_reads"] is not None:
            row["quick_reads"] = bool(row["quick_reads"])
    return rows


def explanation(tool):
    if tool == "watch":
        return (
            "network.quick_reads",
            "monitor_create",
            "本次将创建持续联网的网页巡检任务。",
        )
    if tool in {"search", "fetch", "browse", "subtask_network"}:
        return "network.quick_reads", "network_scope", "本次联网范围需要单独确认。"
    if tool in {"reminder", "repeat", "schedule", "reschedule", "cancel_reminder"}:
        return (
            "notifications.reminders",
            "schedule_change",
            "这会创建或变更持续生效的任务，请核对时间和内容。",
        )
    if tool in {"cap", "quiet", "reduce_notifications", "restore_notifications"}:
        return (
            "notifications.reminders",
            "notification_change",
            "这会改变后续通知的节奏。",
        )
    if tool in {"facts", "recall"}:
        return "memory.extra_history", "share_history", "本次将向模型分享额外历史资料。"
    if tool in {
        "remember",
        "correct_memory",
        "forget_memory",
        "preference",
        "disable_rule",
        "address",
        "undo_address",
    }:
        return "memory.extra_history", "memory_change", "这会修改本机保存的记忆或偏好。"
    if tool in {"path_check", "read", "shell", "share_result", "write", "artifact"}:
        if tool in {"write", "artifact"}:
            return "files.roots", "file_write", "这会在本机保存或修改文件。"
        if tool in {"share_result", "read"}:
            return "files.roots", "share_file", "这会向模型分享文件内容或读取结果。"
        return "files.roots", "file_access", "请核对本次本机访问的目标与范围。"
    if tool.startswith("pi_") or tool == "detach":
        return (
            "project.self",
            tool,
            {
                "pi_start": "项目内容可能交给 Pi 模型处理并产生费用。",
                "pi_command": "这条命令需要单独授权在项目副本中运行。",
                "pi_verify": "本次会在隔离环境中运行验证。",
                "detach": "这会解除当前对话的项目关联。",
            }.get(tool, "本次将保存项目变更，请核对列出的差异。"),
        )
    if tool in {"compare_sources", "subtask_plan"}:
        return (
            "models.tools",
            "model_task",
            "这会将列出的资料或任务交给模型处理，可能产生费用。",
        )
    if tool == "mcp":
        return (
            "models.tools",
            "external_tool",
            "这会将参数交给外部工具，执行前需要确认。",
        )
    return "models.tools", "tool_scope", "请核对本次工具操作的对象与范围。"


@dataclass
class Event:
    store: object
    event_id: str
    tool: str
    operation: str | None
    state: str = "pending"
    recorded: bool = False

    @diagnostic
    def save(self, run, card, capability, sources):
        from recall import signature

        db = self.store.db
        if not db.execute("SELECT enabled FROM decision_settings").fetchone()[0]:
            return
        mid = getattr(run, "goal_mid", None)
        source = db.execute(
            """SELECT id,content FROM messages WHERE sid=? AND role IN ('user','path_question')
            AND (id=? OR ? IS NULL) ORDER BY id DESC LIMIT 1""",
            (run.sid, mid, mid),
        ).fetchone()
        if not source:
            return
        mid, text = source
        digests = {signature(f"会话 {run.sid} · 消息 {mid}", text)}
        digests.update(d for d in sources if re.fullmatch("[0-9a-f]{64}", d))
        if self.tool == "facts":
            # 用已选来源反查索引键，不能把展示标签和原文落入解释历史。
            labels = {item["来源"] for item in card["args"]["依据"]}
            for label in labels:
                if summary := re.search(r" · 总结 #(\d+)$", label):
                    row = db.execute(
                        "SELECT refs FROM memory_summaries WHERE id=?", (summary[1],)
                    ).fetchone()
                    if row:
                        digests.update(json.loads(row[0]))
                else:
                    digests.update(
                        r[0]
                        for r in db.execute(
                            "SELECT digest FROM recall_docs WHERE source=?", (label,)
                        )
                    )
        if any(
            db.execute("SELECT 1 FROM excluded WHERE digest=?", (d,)).fetchone()
            for d in digests
        ):
            return
        sid = (
            getattr(run, "visible_sid", None)
            or getattr(run, "root_sid", None)
            or run.sid
        )
        quick = getattr(run, "reported_quick_reads", getattr(run, "quick_reads", None))
        db.execute("SAVEPOINT decision_insert")
        try:
            db.execute(
                """INSERT INTO decision_events(event_id,sid,branch_sid,mid,task_id,capability_id,
                tool,reason_code,reason,quick_reads,rule_version,stamp,state)
                VALUES(?,?,?,?,?,?,?,?,?,?,1,?,'pending')""",
                (
                    self.event_id,
                    sid,
                    run.sid,
                    mid,
                    run.trace_id,
                    capability,
                    self.tool,
                    card["reason_code"],
                    card["reason"],
                    quick,
                    time.time(),
                ),
            )
            db.executemany(
                "INSERT INTO decision_sources VALUES(?,?)",
                ((self.event_id, d) for d in digests),
            )
        except BaseException:
            db.execute("ROLLBACK TO decision_insert")
            raise
        finally:
            db.execute("RELEASE decision_insert")
        self.recorded = True

    @diagnostic
    def move(self, state):
        previous = self.state
        if previous not in {"pending", "approved", "running"} or state == previous:
            return
        # 执行器依照实际决定推进。只有前一步确实写入时才继续关联诊断。
        self.state = state
        if not self.recorded:
            return
        self.recorded = False
        try:
            self.recorded = self._persist(previous, state)
        finally:
            if not self.recorded:
                # 只更新仍停留在旧状态的本条记录，不覆盖并发终态或重建已清理的数据。
                self.store.db.execute(
                    "UPDATE decision_events SET state='unknown',finished_at=? WHERE event_id=? AND state=?",
                    (time.time(), self.event_id, previous),
                )

    def _persist(self, previous: str, state: str) -> bool:
        db = self.store.db
        receipt = None
        if self.operation and previous == "running":
            row = db.execute(
                "SELECT state FROM action_receipts WHERE id=?", (self.operation,)
            ).fetchone()
            if row and row[0] == "完成":
                state = "completed"
                receipt = self.operation
            elif row or state == "completed":
                state = "unknown"
        now = time.time()
        cursor = db.execute(
            """UPDATE decision_events SET state=?,decided_at=coalesce(decided_at,?),
            started_at=coalesce(started_at,?),finished_at=?,receipt_id=? WHERE event_id=? AND state=?""",
            (
                state,
                now if state in {"approved", "rejected"} else None,
                now if state == "running" else None,
                None if state in {"approved", "running", "queued"} else now,
                receipt,
                self.event_id,
                previous,
            ),
        )
        return cursor.rowcount == 1


# 每次工具调用拥有独立的生命周期，嵌套文件分析与并发任务不共用最近一次审批。
_current = ContextVar("decision_scope", default=None)


MODEL_INPUTS = {"read", "recall", "share_result"}


def tracked(fn):
    @wraps(fn)
    async def invoke(*args, **kwargs):
        events = []
        token = _current.set(events)
        outcome = "failed"
        try:
            result = await fn(*args, **kwargs)
            outcome = "completed"
            return result
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            _current.reset(token)
            for event in events:
                if event.state == "approved":
                    # 返回本机工具结果还不能证明资料已交给模型。由下一轮请求确认。
                    parent = _current.get()
                    if (
                        event.tool in MODEL_INPUTS
                        and outcome == "completed"
                        and parent is not None
                    ):
                        parent.append(event)
                    else:
                        event.move("cancelled")
                elif event.state == "running":
                    # 未收到命令结束事件或中断了写回，不能推断副作用。
                    if event.tool in {"pi_command", "facts"} or (
                        event.tool in {"pi_edit", "pi_create_batch"}
                        and outcome != "completed"
                    ):
                        event.move("unknown")
                    else:
                        event.move(outcome)

    return invoke


def approved(tool=None):
    for event in reversed(_current.get() or []):
        if event.state == "approved" and (tool is None or event.tool == tool):
            return event


def start(tool=None):
    event = approved(tool)
    if event:
        event.move("running")
    return event


def finish(tool, state="completed"):
    for event in reversed(_current.get() or []):
        if event.tool == tool and event.state in {"running", "approved"}:
            event.move(state)
            return


def sharing(selected):
    # 每轮仅有一次工具返回，事实仅在首次确实选中时随请求发送。
    for tool in (*MODEL_INPUTS, "facts"):
        if tool != "facts" or selected:
            event = start(tool)
            if event:
                return event


def submitted(future, accepted):
    event = getattr(future, "decision_event", None)
    if event and event.state == "pending":
        event.move("approved" if accepted else "rejected")


async def ask(run, card, timeout, *, sources=()):
    token = secrets.token_urlsafe()
    future = asyncio.get_running_loop().create_future()
    tool = card["tool"]
    capability, code, reason = explanation(tool)
    event = Event(run.store, secrets.token_hex(16), tool, card.get("operation"))
    card.update(
        token=token,
        event_id=event.event_id,
        reason_code=card.get("reason_code") or code,
        reason=card.get("reason") or reason,
    )
    event.save(run, card, capability, sources)
    if _current.get() is not None:
        _current.get().append(event)
    future.decision_event = event
    run.pending[token] = future
    run.store.pending_decisions.add(event.event_id)
    if tool in ("search", "fetch", "browse"):
        run.web_token = token
    expired = False
    try:
        run.send("approval", card)
        accepted = await asyncio.wait_for(future, timeout)
        submitted(future, accepted)
        return accepted
    except asyncio.TimeoutError:
        expired = True
        event.move("expired")
        raise
    except asyncio.CancelledError:
        event.move("cancelled")
        raise
    finally:
        run.store.pending_decisions.discard(event.event_id)
        run.pending.pop(token, None)
        if getattr(run, "web_token", None) == token:
            run.web_token = None
        run.send("close", {"expired": True} if expired else None)


@diagnostic
def background(store, row, state):
    now = time.time()
    store.db.execute(
        """UPDATE decision_events SET state=?,started_at=coalesce(started_at,?),finished_at=?
        WHERE task_id=? AND branch_sid=? AND mid=? AND tool IN ('subtask_plan','subtask_network')
        AND state IN ('queued','running','unknown','approved')""",
        (
            state,
            now if state == "running" else None,
            None if state in {"queued", "running"} else now,
            row["trace"],
            row["sid"],
            row["mid"],
        ),
    )


class Settings(BaseModel):
    enabled: StrictBool
    clear: StrictBool = False


def routes(app, store):
    @app.get("/api/decision-events/settings")
    async def settings():
        return dict(
            enabled=bool(
                store.db.execute("SELECT enabled FROM decision_settings").fetchone()[0]
            )
        )

    @app.post("/api/decision-events/settings")
    async def update(req: Settings):
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE decision_settings SET enabled=?", (req.enabled,))
            if req.clear:
                db.execute("DELETE FROM decision_events")
        return await settings()
