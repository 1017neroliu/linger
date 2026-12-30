"""只保存枚举、数字及本机收件箱关联号。缺测值保持 NULL。"""

from datetime import date, datetime
import hashlib
import logging
import math
from pathlib import Path
import sqlite3
from statistics import median
import time
from typing import Literal
from core.affordances import CATALOG
from fastapi import HTTPException
from pydantic import BaseModel, StrictBool, Field

TABLES = {
    "quality_events",
    "quality_settings",
    "quality_week",
    "quality_rounds",
    "skill_metadata",
    "quality_diary",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS quality_settings(id INTEGER PRIMARY KEY,enabled INTEGER,version INTEGER);
INSERT OR IGNORE INTO quality_settings VALUES(1,1,1);
CREATE TABLE IF NOT EXISTS quality_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, stamp REAL, build TEXT, scene TEXT, status TEXT, evidence INTEGER,
 first_ms REAL,elapsed_ms REAL,calls INTEGER,retries INTEGER,cost REAL,questions INTEGER,
 repeats INTEGER,actions INTEGER,approvals INTEGER,delay_ms REAL,item INTEGER,seen INTEGER DEFAULT 0,confirmed INTEGER DEFAULT 0);
CREATE TRIGGER IF NOT EXISTS quality_unlink AFTER DELETE ON activity_items BEGIN
 UPDATE quality_events SET item=NULL WHERE item=old.id;
END;
CREATE INDEX IF NOT EXISTS quality_item ON quality_events(item) WHERE item IS NOT NULL;
CREATE INDEX IF NOT EXISTS quality_build ON quality_events(build,stamp);
CREATE TABLE IF NOT EXISTS quality_week(week TEXT PRIMARY KEY,kind TEXT,hits INTEGER,samples TEXT);
CREATE TABLE IF NOT EXISTS quality_rounds(release_key TEXT,number INTEGER,benefit INTEGER,reason TEXT,PRIMARY KEY(release_key,number));
CREATE TABLE IF NOT EXISTS quality_diary(day TEXT PRIMARY KEY,helpful TEXT,rework TEXT);
"""


def build_id():
    root = Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    for pattern in (
        "*.py",
        "core/*.py",
        "web/*.js",
        "web/components/*.js",
        "web/*.html",
        "web/*.css",
        "memory/*.py",
        "pi_bridge/*.py",
        "pi_bridge/*.ts",
    ):
        for path in sorted(root.glob(pattern)):
            if not path.is_symlink():
                h.update(str(path.relative_to(root)).encode())
                h.update(path.read_bytes())
    return h.hexdigest()[:16]


BUILD = build_id()
TASKS = {"success", "timeout", "abandoned", "cancelled", "failed"}
STATUSES = {
    "delegation": TASKS,
    "chat": TASKS,
    "skill": TASKS,
    "reminder": {"inbox", "quiet", "missed"},
    "proactive": {"pending", "useful", "acted", "disturbed", "dismissed"},
}
STATUSES.update({"help." + key: {"inspected", "opened", "failed", "returned"} for key in CATALOG})
FIELDS = (
    "first_ms",
    "elapsed_ms",
    "calls",
    "retries",
    "cost",
    "questions",
    "repeats",
    "actions",
    "approvals",
    "delay_ms",
    "item",
)


def enabled(store):
    return bool(
        store.db.execute("SELECT enabled FROM quality_settings WHERE id=1").fetchone()[
            0
        ]
    )


def emit(store, scene, status, *, evidence=False, **metrics):
    if (
        status not in STATUSES.get(scene, ())
        or not isinstance(evidence, bool)
        or set(metrics) - set(FIELDS)
        or any(
            v is not None and (type(v) not in (float, int) or not 0 <= v < 1e15)
            for v in metrics.values()
        )
    ):
        raise ValueError("质量事件仅接受限定类型与非负数值")
    store.db.execute(
        """INSERT INTO quality_events(stamp,build,scene,status,evidence,first_ms,elapsed_ms,calls,retries,cost,questions,repeats,actions,approvals,delay_ms,item)
        SELECT ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,? WHERE (SELECT enabled FROM quality_settings WHERE id=1)""",
        (
            time.time(),
            BUILD,
            scene,
            status,
            evidence,
            *(metrics.get(k) for k in FIELDS),
        ),
    )


def record(store, *args, **kwargs):
    try:
        emit(store, *args, **kwargs)
    except (sqlite3.Error, ValueError):
        logging.warning("本机质量事件未记录")


def finish(run, started, outcome, timeout, delegation):
    db = run.store.db
    scope = f"对话 {run.sid} · " + run.trace_id
    comparison = getattr(run, "comparison", None)
    if comparison:
        scope = f"资料对照 chat-{run.sid}-{run.goal_mid}"
    try:
        if not enabled(run.store):
            return
        calls, cost = db.execute(
            """SELECT count(*),CASE WHEN count(*)=0 THEN 0 WHEN min(coalesce(c.rate,0))>0 AND max(u.estimated)=0 THEN sum(u.cost) END FROM usage u LEFT JOIN usage_context c ON u.id=c.usage_id WHERE u.scope=?""",
            (scope,),
        ).fetchone()
        status = (
            "timeout"
            if timeout
            else {
                "已完成": "success",
                "已取消": "cancelled",
                "未获批准": "abandoned",
            }.get(outcome, "failed")
        )
        evidence = bool(
            run.trace
            and run.plan
            and not run.plan.missing()
            and db.execute(
                "SELECT 1 FROM execution_trace WHERE scope=? AND state='完成'", (scope,)
            ).fetchone()
        )
        if comparison:
            delegation = True
            evidence = bool(
                db.execute(
                    "SELECT 1 FROM source_trials WHERE task=? AND state='verified'",
                    (f"chat-{run.sid}-{run.goal_mid}",),
                ).fetchone()
            )
        scene = (
            "delegation"
            if delegation
            else "skill" if run.skill or getattr(run, "recipe", None) else "chat"
        )
        record(
            run.store,
            scene,
            status,
            evidence=evidence,
            first_ms=run.first_ms,
            elapsed_ms=(time.monotonic() - started) * 1000,
            calls=calls,
            cost=cost,
            approvals=run.approvals,
            retries=getattr(run.plan, "failures", None),
        )
    except sqlite3.Error:
        logging.warning("本机质量指标不可用")


def reminder(store, job, item, online_since):
    now = time.time()
    due = job["due"]
    start, end, cap = store.db.execute(
        "SELECT start,end,cap FROM rhythm WHERE id=1"
    ).fetchone()
    if due is None:
        return
    quiet = (
        not cap or (datetime.fromtimestamp(due).hour - start) % 24 < (end - start) % 24
    )
    record(
        store,
        "reminder",
        "missed" if due < online_since else "quiet" if quiet else "inbox",
        delay_ms=max(0, (now - due) * 1000),
        item=item,
    )


def summary(store, build=BUILD):
    rows = store.rows(
        "SELECT * FROM quality_events WHERE build=? ORDER BY stamp", build
    )
    jobs = [r for r in rows if r["scene"] == "delegation"]
    reminders = [r for r in rows if r["scene"] == "reminder"]
    delays = sorted(
        r["delay_ms"]
        for r in reminders
        if r["status"] == "inbox" and r["delay_ms"] is not None
    )
    tips = [r for r in rows if r["scene"] == "proactive"]
    disturbed = [
        dict(id=r["id"], stamp=r["stamp"], item=r["item"])
        for r in tips
        if r["status"] == "disturbed"
    ]
    cancelled = sum(r["status"] == "cancelled" for r in jobs)
    measures = {}
    for scene in ("chat", "skill", "delegation"):
        measures[scene] = {}
        for k in FIELDS[:-2]:
            values = [r[k] for r in rows if r["scene"] == scene and r[k] is not None]
            measures[scene][k] = [median(values) if values else None, len(values)]
    return dict(
        build=build,
        count=len(rows),
        enabled=enabled(store),
        success=[
            sum(r["status"] == "success" and r["evidence"] for r in jobs),
            len(jobs) - cancelled,
        ],
        cancelled=cancelled,
        outcomes={k: sum(r["status"] == k for r in jobs) for k in sorted(TASKS)},
        inbox=[
            delays[math.ceil(0.95 * len(delays)) - 1] if delays else None,
            len(delays),
        ],
        missed=sum(r["status"] == "missed" for r in reminders),
        quiet=sum(r["status"] == "quiet" for r in reminders),
        read=sum(r["seen"] for r in reminders),
        confirmed=sum(r["confirmed"] for r in reminders),
        pending_burden=[
            dict(id=r["id"], stamp=r["stamp"], status=r["status"])
            for r in jobs
            if r["actions"] is None and r["status"] != "cancelled"
        ][-10:],
        helpful=[sum(r["status"] in ("useful", "acted") for r in tips), len(tips)],
        pending=sum(r["status"] == "pending" for r in tips),
        disturbed=disturbed,
        sufficient=len(tips) >= 20
        and tips[-1]["stamp"] - tips[0]["stamp"] >= 14 * 86400,
        help={key: {outcome: sum(r["scene"] == "help." + key and r["status"] == outcome for r in rows)
                    for outcome in ("inspected", "opened", "failed", "returned")} for key in CATALOG},
        medians=measures,
    )


class Burden(BaseModel):
    questions: int = Field(ge=0, le=1000, strict=True)
    repeats: int = Field(ge=0, le=1000, strict=True)
    actions: int = Field(ge=0, le=1000, strict=True)


class Settings(BaseModel):
    enabled: StrictBool
    clear: StrictBool = False


class Feedback(BaseModel):
    choice: Literal["useful", "acted", "disturbed", "dismissed"]


class Pick(BaseModel):
    kind: str
    latest: int


Category = Literal["提醒", "续办", "记忆", "建议", "附件", "模型", "恢复", "界面", "无"]


class Diary(BaseModel):
    helpful: Category
    rework: Category


def weekly(store):
    import json
    from core.improvement_signals import SUGGESTIONS

    rows = store.rows(
        "SELECT * FROM quality_week WHERE week=?", date.today().strftime("%G-W%V")
    )
    if rows:
        r = rows[0]
        return dict(
            **{**r, "samples": json.loads(r["samples"])},
            expected=SUGGESTIONS[r["kind"]],
            risk="调整可能增加追问或误拦正常任务，复测相邻场景。",
            undo="还原交互设置、撤销偏好或停用技能。代码更改从恢复点回退。",
        )


def routes(app, store):
    db = store.db

    @app.get("/api/quality")
    async def get(build: str = BUILD):
        return dict(
            **summary(store, build),
            current=BUILD,
            builds=[
                r[0] for r in db.execute("SELECT DISTINCT build FROM quality_events")
            ],
            week=weekly(store),
            diary=store.rows("SELECT * FROM quality_diary ORDER BY day DESC LIMIT 14"),
        )

    @app.post("/api/quality/burden/{event}")
    async def burden(event: int, req: Burden):
        if (
            not enabled(store)
            or not db.execute(
                "UPDATE quality_events SET questions=?,repeats=?,actions=? WHERE scene='delegation' AND id=? AND actions IS NULL AND status!='cancelled'",
                (req.questions, req.repeats, req.actions, event),
            ).rowcount
        ):
            raise HTTPException(409, "指标未启用或该事件已失效")
        return True

    @app.post("/api/quality/notification/{item}")
    async def confirm(item: int):
        if (
            not enabled(store)
            or not db.execute(
                "UPDATE quality_events SET confirmed=1 WHERE scene='reminder' AND item=? AND confirmed=0",
                (item,),
            ).rowcount
        ):
            raise HTTPException(409, "提醒不可用或已确认")
        return True

    @app.post("/api/quality/settings")
    async def settings(req: Settings):
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE quality_settings SET enabled=? WHERE id=1", (req.enabled,)
            )
            if req.clear:
                db.execute("DELETE FROM quality_events")
                db.execute("DELETE FROM quality_diary")
                db.execute("DELETE FROM quality_week")
        return True

    @app.post("/api/quality/week")
    async def pick(req: Pick):
        import json
        from core.improvement_signals import discover

        row = next(
            (
                r
                for r in discover(store)
                if r["kind"] == req.kind
                and r["latest"] == req.latest
                and r["hits"] >= 2
            ),
            None,
        )
        if (
            not row
            or not enabled(store)
            or not db.execute(
                "INSERT OR IGNORE INTO quality_week VALUES(?,?,?,?)",
                (
                    date.today().strftime("%G-W%V"),
                    req.kind,
                    row["hits"],
                    json.dumps(row["samples"]),
                ),
            ).rowcount
        ):
            raise HTTPException(409, "本周已选、指标关闭或样本已变化")
        return weekly(store)

    @app.post("/api/quality/diary")
    async def diary(req: Diary):
        if not enabled(store):
            raise HTTPException(409, "指标已关闭")
        db.execute(
            "INSERT OR REPLACE INTO quality_diary VALUES(?,?,?)",
            (date.today().isoformat(), req.helpful, req.rework),
        )
        return True

    @app.post("/api/quality/feedback/{item}")
    async def feedback(item: int, req: Feedback):
        if (
            not enabled(store)
            or not db.execute(
                "UPDATE quality_events SET status=? WHERE scene='proactive' AND item=? AND status='pending'",
                (req.choice, item),
            ).rowcount
        ):
            raise HTTPException(409, "建议不存在、已反馈或指标关闭")
        return True
