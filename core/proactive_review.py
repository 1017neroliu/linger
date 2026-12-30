"""本机七天回看。保存变化指纹，投递时从仍然有效的目标与消息重建建议。"""

import hashlib
import time
from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, StrictBool

from memory import followup_state as state, turn_topics
from recall import signature

WEEK = 7 * 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS proactive_trial(id INTEGER PRIMARY KEY,started REAL,enabled INTEGER,day TEXT);
CREATE TABLE IF NOT EXISTS proactive_steps(step INTEGER PRIMARY KEY,goal INTEGER,blocker TEXT,due TEXT,fingerprint TEXT);
CREATE TABLE IF NOT EXISTS proactive_review(
 id INTEGER PRIMARY KEY AUTOINCREMENT,mid INTEGER,source TEXT,step INTEGER,kind TEXT,
 fingerprint TEXT UNIQUE,stamp REAL,queued INTEGER,feedback TEXT DEFAULT '',activity INTEGER);
CREATE INDEX IF NOT EXISTS review_source ON proactive_review(source);
CREATE INDEX IF NOT EXISTS review_mid ON proactive_review(mid);
CREATE TABLE IF NOT EXISTS proactive_activity(activity INTEGER PRIMARY KEY,mid INTEGER,source TEXT);
CREATE TRIGGER IF NOT EXISTS clear_review_link AFTER DELETE ON activity_items BEGIN
 DELETE FROM proactive_activity WHERE activity=old.id;
END;
CREATE TRIGGER IF NOT EXISTS forget_review_activity AFTER DELETE ON proactive_activity BEGIN
 DELETE FROM activity_items WHERE id=old.activity AND kind='目标变化';
END;
CREATE TRIGGER IF NOT EXISTS exclude_review AFTER INSERT ON excluded BEGIN
 DELETE FROM proactive_review WHERE source=new.digest;
 DELETE FROM proactive_activity WHERE source=new.digest;
END;
CREATE TRIGGER IF NOT EXISTS edit_review AFTER UPDATE OF role,content,sid ON messages BEGIN
 DELETE FROM proactive_review WHERE mid=old.id;
 DELETE FROM proactive_activity WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS erase_review AFTER DELETE ON messages BEGIN
 DELETE FROM proactive_review WHERE mid=old.id;
 DELETE FROM proactive_activity WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS expire_review AFTER DELETE ON turn_topics BEGIN
 DELETE FROM proactive_review WHERE mid=old.mid AND step IS NULL AND kind=old.key;
END;
"""


def digest(*values):
    return hashlib.sha256(repr(values).encode()).hexdigest()


def steps(store, *, session_id=None):
    from core.experience import paused
    from discovery import valid_evidence

    if not store.rows("PRAGMA table_info(goal_steps)"):
        return
    for row in store.rows(
        """SELECT s.*,g.title goal_title,g.sid FROM goal_steps s JOIN goals g ON g.id=s.goal_id
        WHERE g.done=0 AND (? IS NULL OR g.sid=?)
        AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=g.sid AND archived=1)""",
        session_id,
        session_id,
    ):
        sid = row["sid"]
        if store.rows(
            "SELECT 1 FROM goal_state WHERE goal=? AND (status IN ('暂停','已取消','已完成'))",
            row["goal_id"],
        ):
            continue
        if row["status"] in (
            "取消",
            "暂停",
            "已完成",
            "已取消",
            "done",
            "paused",
            "cancelled",
            "canceled",
        ) or paused(store, sid):
            continue
        mid = row.get("source_mid")
        source = None
        if mid:
            msg = store.db.execute(
                "SELECT content,sid FROM messages WHERE id=? AND role='user' AND (? IS NULL OR sid=?)",
                (mid, session_id, session_id),
            ).fetchone()
            if not msg or not valid_evidence(
                store,
                dict(mid=mid, sid=msg["sid"], quote=msg["content"]),
                {},
                goal_id=row["goal_id"],
            ):
                continue
            source = signature(f"会话 {msg['sid']} · 消息 {mid}", msg["content"])
        title, step = row["goal_title"], row["title"]
        reason = (
            (row["blocked_reason"] or "").strip()
            if row["status"] in ("阻塞", "已阻塞", "blocked")
            else ""
        )
        due = row["due_at"] or ""
        if (
            not title
            or not step
            or not turn_topics._eligible(store, f"{title} {step} {reason} {due}")
        ):
            continue
        key = digest(row["goal_id"], row["id"], title, step, reason, due, source)
        yield dict(
            step=row["id"],
            goal=row["goal_id"],
            sid=sid,
            topic=title,
            label=step,
            mid=mid,
            source=source,
            blocker=reason,
            due=due,
            fingerprint=key,
            scope=f"goal:{row['goal_id']}",
        )


def collect(store, stamp):
    from core.proactive import rank

    db = store.db
    db.execute("INSERT OR IGNORE INTO proactive_trial VALUES(1,?,0,'')", (stamp,))
    trial = store.rows("SELECT * FROM proactive_trial WHERE id=1")[0]
    eligible = stamp >= trial["started"] + WEEK
    enabled = eligible and bool(trial["enabled"])
    day = datetime.fromtimestamp(stamp).date().isoformat()
    result = dict(
        eligible=eligible,
        enabled=enabled,
        available_at=trial["started"] + WEEK,
        items=[],
        states=[],
        ready=False,
    )
    if turn_topics.ingest(store, stamp)[1]:
        return result
    db.execute("DELETE FROM proactive_review WHERE stamp<?", (stamp - WEEK,))
    db.execute("DELETE FROM followup_state WHERE until>0 AND until<=?", (stamp,))
    db.execute(
        "DELETE FROM followup_sources WHERE NOT EXISTS(SELECT 1 FROM followup_state WHERE source_mid=mid)"
    )
    result["states"] = store.rows(
        "SELECT rowid id,subject,topic,scope,state,until,updated_at FROM followup_state ORDER BY updated_at DESC"
    )
    live = {}
    for item in rank(store, stamp, history=True):
        mid = item["mids"][0]
        topic = state.canonical(item["topic"])
        evidence = db.execute(
            "SELECT source,stamp FROM turn_topics WHERE mid=? AND key=?", (mid, topic)
        ).fetchone()
        if not evidence or evidence["stamp"] < stamp - WEEK:
            continue
        key = digest(mid, topic, item.get("article"))
        db.execute(
            """INSERT OR IGNORE INTO proactive_review(mid,source,kind,fingerprint,stamp,queued)
            VALUES(?,?,?,?,?,0)""",
            (mid, evidence["source"], topic, key, stamp),
        )
        live[key] = dict(
            topic=item["topic"],
            reason=item["reason"],
            text=item["text"],
            scope="topic",
            sid=item["sid"],
            score=item["score"],
        )
    seen = {}
    muted = state.muted(store, stamp)
    for step in steps(store):
        ident, key = step["step"], step["fingerprint"]
        if store.rows(
            "SELECT 1 FROM goal_state WHERE goal=? AND pending!=''", step["goal"]
        ):
            seen[ident] = None
            db.execute("UPDATE proactive_review SET queued=0 WHERE step=?", (ident,))
            continue
        seen[ident] = step
        prior = db.execute(
            "SELECT * FROM proactive_steps WHERE step=?", (ident,)
        ).fetchone()
        if not prior or prior["fingerprint"] != key:
            db.execute(
                """INSERT OR REPLACE INTO proactive_steps VALUES(?,?,?,?,?)""",
                (
                    ident,
                    step["goal"],
                    digest(step["blocker"]),
                    digest(step["due"]),
                    key,
                ),
            )
        if any(
            state.pair(label) in muted
            or state.blocked(store, label, stamp, step["scope"])
            for label in (step["topic"], step["label"])
        ):
            seen[ident] = None
            db.execute(
                "UPDATE proactive_review SET queued=0 WHERE step=? AND feedback!='later'",
                (ident,),
            )
            continue
        if not prior or prior["goal"] != step["goal"] or prior["fingerprint"] != key:
            db.execute("UPDATE proactive_review SET queued=0 WHERE step=?", (ident,))
            if not prior or prior["goal"] != step["goal"]:
                continue
            if step["blocker"] and digest(step["blocker"]) != prior["blocker"]:
                kind = "阻塞"
            elif step["due"] and digest(step["due"]) != prior["due"]:
                kind = "改期"
            else:
                continue
            db.execute(
                """INSERT OR REPLACE INTO proactive_review(mid,source,step,kind,fingerprint,stamp,queued)
                VALUES(?,?,?,?,?,?,?)""",
                (step["mid"], step["source"], ident, kind, key, stamp, int(enabled)),
            )
        live[key] = step
    for old in store.rows("SELECT step FROM proactive_steps"):
        if old["step"] not in seen:
            db.execute("DELETE FROM proactive_steps WHERE step=?", (old["step"],))
            db.execute("DELETE FROM proactive_review WHERE step=?", (old["step"],))
    for row in store.rows("SELECT * FROM proactive_review ORDER BY stamp DESC,id DESC"):
        item = live.get(row["fingerprint"])
        if not item:
            old = seen.get(row["step"])
            if old and row["source"] == old["source"]:
                result["items"].append(
                    dict(
                        id=row["id"],
                        stamp=row["stamp"],
                        feedback=row["feedback"],
                        activity=row["activity"],
                        ready=False,
                        expired=True,
                        topic=old["topic"],
                        reason=f"「{old['label']}」曾有{row['kind']}变化",
                        text="步骤已有更新，原建议已失效。",
                    )
                )
            continue
        if row["step"] is not None:
            if row["kind"] == "阻塞":
                reason = f"「{item['label']}」新增阻塞，{item['blocker']}"
                text = "先确认还缺哪些材料、由谁提供和预计到达时间。"
            else:
                reason = f"「{item['label']}」截止时间已更新为 {item['due']}"
                text = "核对新日期前需要完成的步骤，重新安排交付顺序。"
            item.update(
                reason=reason, text=text, score=0.96 if row["kind"] == "阻塞" else 0.91
            )
        # 普通兴趣和试用期历史只供查阅。状态、反馈与来源检查先于排序。
        ready = bool(
            enabled
            and row["queued"]
            and trial["day"] != day
            and not row["activity"]
            and row["feedback"] in ("", "later")
        )
        result["ready"] |= ready
        result["items"].append(
            dict(
                id=row["id"],
                stamp=row["stamp"],
                feedback=row["feedback"],
                activity=row["activity"],
                ready=ready,
                mid=row["mid"],
                **{
                    k: item[k]
                    for k in ("topic", "scope", "sid", "reason", "text", "score")
                },
            )
        )
    return result


def configure(store, stamp, enabled):
    current = collect(store, stamp)
    if enabled and not current["eligible"]:
        raise HTTPException(409, "本机静默回看满 7 天后才能开启")
    store.db.execute("UPDATE proactive_trial SET enabled=? WHERE id=1", (enabled,))
    if not enabled:
        store.db.execute("UPDATE proactive_review SET queued=0")
    return collect(store, stamp)


def feedback(store, stamp, ident, action):
    current = collect(store, stamp)
    item = next(
        (r for r in current["items"] if r["id"] == ident and not r.get("expired")), None
    )
    if not item:
        raise HTTPException(409, "建议已失效，请刷新")
    store.db.execute(
        "UPDATE proactive_review SET feedback=?,queued=CASE WHEN ?='later' THEN queued ELSE 0 END WHERE id=?",
        (action, action, ident),
    )
    if action in ("later", "done", "blocked"):
        state.set_state(
            store,
            *state.pair(item["topic"]),
            "paused" if action == "later" else action,
            stamp,
            scope=item["scope"],
            until=stamp + 3600 if action == "later" else 0,
        )
    store.audit(item["sid"], "主动反馈", f"{ident} {action}")
    return collect(store, stamp)


class Switch(BaseModel):
    enabled: StrictBool


class Resume(BaseModel):
    subject: str
    topic: str
    scope: str
    updated_at: float


class Feedback(BaseModel):
    action: Literal["later", "done", "blocked", "useful", "disturbing"]


def routes(app, store):
    @app.get("/api/proactive")
    async def review():
        return collect(store, time.time())

    @app.post("/api/proactive")
    async def switch(body: Switch):
        return configure(store, time.time(), body.enabled)

    @app.post("/api/proactive/{ident}/feedback")
    async def respond(ident: int, body: Feedback):
        return feedback(store, time.time(), ident, body.action)

    @app.post("/api/proactive/state/{ident}/resume")
    async def resume(ident: int, body: Resume):
        if not store.db.execute(
            "DELETE FROM followup_state WHERE rowid=? AND subject=? AND topic=? AND scope=? AND updated_at=?",
            (ident, body.subject, body.topic, body.scope, body.updated_at),
        ).rowcount:
            raise HTTPException(409, "状态已变化，请刷新")
        return collect(store, time.time())
