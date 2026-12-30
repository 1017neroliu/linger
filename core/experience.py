"""以用户证据为依据的场景偏好、应用统计、近期进展与静默。"""

import re
import time
from datetime import datetime, timedelta
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field

from core import improvement_signals

SCHEMA = improvement_signals.SCHEMA + """
CREATE TABLE IF NOT EXISTS skill_use(mid INTEGER PRIMARY KEY,name TEXT,revision INTEGER);
CREATE TABLE IF NOT EXISTS preference_history(rule_id INTEGER,revision INTEGER,rule TEXT,scene TEXT,enabled INTEGER,PRIMARY KEY(rule_id,revision));
CREATE TABLE IF NOT EXISTS progress_entries(sid INTEGER PRIMARY KEY,mid INTEGER,stamp REAL);
CREATE TABLE IF NOT EXISTS pi_usage(id INTEGER PRIMARY KEY,sid INTEGER,stamp TEXT,model TEXT,tokens INTEGER);
CREATE TABLE IF NOT EXISTS preferences(id INTEGER PRIMARY KEY,rule TEXT,scene TEXT,enabled INTEGER,revision INTEGER,source TEXT,UNIQUE(rule,scene));
CREATE INDEX IF NOT EXISTS preferences_source ON preferences(source);
CREATE TABLE IF NOT EXISTS rule_use(mid INTEGER,rule INTEGER,revision INTEGER,PRIMARY KEY(mid,rule));
CREATE TABLE IF NOT EXISTS topic_pause(sid INTEGER PRIMARY KEY,until REAL,mid INTEGER);
CREATE TRIGGER IF NOT EXISTS save_preference_revision BEFORE UPDATE ON preferences BEGIN
 INSERT OR IGNORE INTO preference_history VALUES(old.id,old.revision,old.rule,old.scene,old.enabled);
END;
CREATE TRIGGER IF NOT EXISTS forget_preference AFTER DELETE ON preferences BEGIN
 DELETE FROM preference_history WHERE rule_id=old.id;
 DELETE FROM rule_use WHERE rule=old.id;
END;
"""
TABLES = improvement_signals.TABLES | {
    "skill_use",
    "preference_history",
    "progress_entries",
    "pi_usage",
    "preferences",
    "rule_use",
    "topic_pause",
}
SCENES = {
    "技术分析": r"技术|架构|分析|故障|调试|代码|性能|报错|SQL|Python",
    "总结": r"总结|摘要|概括|归纳|综述|小结",
    "写作": r"撰写|写作|写一|故事|小说|文章",
    "推荐": r"推荐|建议|周末|去哪",
    "编程": r"代码|项目|实现|修改|编程|测试|修复",
}


class Preference(BaseModel):
    rule: str = Field(min_length=2, max_length=240)
    scene: Literal["技术分析", "写作", "推荐", "编程", "总结", "全局"]
    source: str = Field(default="", max_length=40)
    id: int = 0
    revision: int = 0
    enabled: bool = True


def paused(store, sid):
    return bool(
        store.db.execute(
            "SELECT 1 FROM topic_pause WHERE sid=? AND until>?", (sid, time.time())
        ).fetchone()
    )


def rest(store, sid, text):
    if not re.fullmatch(
        r"(?:我|今天|我今天)?(?:太累了|累了|有点累|好累)?[，, ]*(?:今天)?(?:先不弄了|先不做了|先休息了|先到这里|先到这吧|不想被打扰了)[。！! ]*",
        text,
    ):
        return False
    end = (
        (datetime.now() + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    store.db.execute(
        "INSERT OR REPLACE INTO topic_pause SELECT ?,?,max(id) FROM messages WHERE sid=? AND role='user'",
        (sid, end, sid),
    )
    store.db.execute(
        """INSERT OR REPLACE INTO progress_entries SELECT ?,max(id),? FROM messages WHERE sid=? AND role='user' AND id<(SELECT mid FROM topic_pause WHERE sid=?) AND content NOT LIKE '/%'""",
        (sid, time.time(), sid, sid),
    )
    return True


def resume_hint(store, text):
    from recall import signature, terms

    if not re.search("继续|上次|之前|接着|做到哪", text):
        return None
    tokens = {
        w
        for w in terms(text)
        if len(w) > 1 and w not in ("继续", "上次", "之前", "接着", "做到", "到哪")
    }
    rows = store.rows(
        """SELECT p.sid,p.mid,m.content FROM progress_entries p JOIN messages m ON m.id=p.mid AND m.sid=p.sid WHERE m.role='user' AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=p.sid) AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=p.sid) AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=p.sid AND archived=1) ORDER BY p.stamp DESC LIMIT 10"""
    )
    for row in rows:
        key = signature(f"会话 {row['sid']} · 消息 {row['mid']}", row["content"])
        if store.rows("SELECT 1 FROM excluded WHERE digest=?", key):
            continue
        if tokens.intersection(terms(row["content"])) or (
            len(rows) == 1 and text in ("继续", "接着上次")
        ):
            return {
                "来源": f"会话 {row['sid']} · 消息 {row['mid']}",
                "内容": store.clean(row["content"])[:450],
            }
    return None


def candidates(store):
    from recall import signature

    choices = []
    for r in store.rows(
        """SELECT id,sid,content FROM messages m WHERE role='user' AND (content LIKE '以后请%' OR content LIKE '我希望以后%' OR content LIKE '以后%先%') AND length(content)<=240 AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=m.sid) AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=m.sid AND archived=1) AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=m.sid) ORDER BY id DESC LIMIT 30"""
    ):
        if store.rows(
            "SELECT 1 FROM excluded WHERE digest=?",
            signature(f"会话 {r['sid']} · 消息 {r['id']}", r["content"]),
        ):
            continue
        if not re.search("今天|这次|暂时|隐私|密钥|密码", r["content"]):
            choices.append(
                dict(source="m" + str(r["id"]), rule=r["content"], basis="明确表达")
            )
    for r in store.rows(
        """SELECT reason,count(*) n,max(mid) mid FROM response_feedback f WHERE length(reason) BETWEEN 3 AND 240 AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=f.sid) AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=f.sid) AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=f.sid AND archived=1) GROUP BY reason HAVING count(DISTINCT sid)>=2 AND count(*)>=3 AND min(rating)=max(rating)"""
    ):
        choices.append(
            dict(
                source="f" + str(r["mid"]),
                rule=r["reason"],
                basis=f"跨会话反馈 {r['n']} 次",
            )
        )
    return [
        c
        for c in choices
        if store.clean(c["rule"]) == c["rule"]
        and not store.rows("SELECT 1 FROM preferences WHERE source=?", c["source"])
        and not store.rows("SELECT 1 FROM excluded WHERE digest=?", signature("偏好候选", c["source"]))
    ]


def source_valid(store, source):
    if not source:
        return True
    if not re.fullmatch("[mf][0-9]+", source):
        return False
    mid = int(source[1:])
    if source.startswith("m"):
        from recall import signature

        row = store.db.execute(
            """SELECT sid,content FROM messages m WHERE id=? AND role='user'
            AND NOT EXISTS (SELECT 1 FROM pi_sessions WHERE sid=m.sid)
            AND NOT EXISTS (SELECT 1 FROM session_flags WHERE sid=m.sid AND archived=1)
            AND NOT EXISTS (SELECT 1 FROM peers WHERE sid=m.sid)""",
            (mid,),
        ).fetchone()
        return bool(
            row
            and not store.rows(
                "SELECT 1 FROM excluded WHERE digest=?",
                signature(f"会话 {row['sid']} · 消息 {mid}", row["content"]),
            )
        )
    return bool(
        store.rows(
            "SELECT reason FROM response_feedback f WHERE reason=(SELECT reason FROM response_feedback WHERE mid=?) AND NOT EXISTS (SELECT 1 FROM pi_sessions WHERE sid=f.sid) AND NOT EXISTS (SELECT 1 FROM peers WHERE sid=f.sid) AND NOT EXISTS (SELECT 1 FROM session_flags WHERE sid=f.sid AND archived=1) GROUP BY reason HAVING count(DISTINCT sid)>=2 AND count(*)>=3 AND max(rating)=min(rating) AND max(mid)>=?",
            mid,
            mid,
        )
    )


def invalidate(store):
    for row in store.rows(
        "SELECT id,source FROM preferences WHERE enabled=1 AND source!=''"
    ):
        if not source_valid(store, row["source"]):
            store.db.execute(
                "UPDATE preferences SET enabled=0, revision=revision+1 WHERE id=?",
                (row["id"],),
            )


def retire_source(store, source):
    from memory.forget import exclude_source
    from recall import signature

    if source.startswith("m"):
        mid = int(source[1:])
        message = store.db.execute(
            "SELECT sid,content FROM messages WHERE id=? AND role='user'", (mid,)
        ).fetchone()
        if message:
            sid, text = message
            digest = signature(f"会话 {sid} · 消息 {mid}", text)
            exclude_source(store, digest, mid=mid, sid=sid)
    elif source.startswith("f"):
        store.db.execute(
            "INSERT OR IGNORE INTO excluded VALUES(?)", (signature("偏好候选", source),)
        )


def save_preference(store, p: Preference, *, confirmed_source=""):
    """设置和聊天均在写事务中调用。聊天来源只能由服务端绑定。"""
    if confirmed_source and not source_valid(store, confirmed_source):
        raise HTTPException(409, "原发言已失效，请重新确认")
    if not p.rule.strip() or store.clean(p.rule) != p.rule:
        raise HTTPException(400, "规则为空或包含敏感内容")
    if store.rows(
        "SELECT 1 FROM preferences WHERE rule=? AND scene=? AND id!=?",
        p.rule,
        p.scene,
        p.id,
    ):
        raise HTTPException(409, "规则已存在")
    if p.id:
        existing = store.db.execute(
            "SELECT source,rule,scene FROM preferences WHERE id=?", (p.id,)
        ).fetchone()
        source = confirmed_source or (existing["source"] if existing else "")
        if p.enabled and not source_valid(store, source):
            raise HTTPException(409, "原依据已失效，无法重新启用")
        changed = existing and (p.rule, p.scene) != (existing["rule"], existing["scene"])
        if changed and not confirmed_source:
            # 手动替代是新的直接依据。原消息不能再作为独立风格要求或原文摘要进入上下文。
            source = ""
        if not store.db.execute(
            "UPDATE preferences SET rule=?,scene=?,enabled=?,source=?,revision=revision+1 WHERE id=? AND revision=?",
            (p.rule, p.scene, p.enabled, source, p.id, p.revision),
        ).rowcount:
            raise HTTPException(409, "规则版本已变化")
        if changed and existing["source"] and existing["source"] != source:
            retire_source(store, existing["source"])
    else:
        if p.source and not any(c["source"] == p.source for c in candidates(store)):
            raise HTTPException(409, "依据已变化")
        store.db.execute(
            "INSERT INTO preferences(rule,scene,source,enabled,revision) VALUES(?,?,?,?,1)",
            (p.rule, p.scene, confirmed_source or p.source, p.enabled),
        )


def active_preferences(store):
    invalidate(store)
    return store.rows(
        "SELECT id,rule,scene,revision FROM preferences WHERE enabled=1 ORDER BY id DESC"
    )


def exception(text):
    """返回仅当前消息跳过的编号，0 表示临时表达要求优先于全部风格规则。"""
    match = re.match(r"(?:本次|这次|本轮)例外\s*#(\d{1,9})(?=\s|[，,。:：]|$)", text)
    if match:
        return int(match[1])
    if re.search(r"(?:本次|这次|这一回|本轮|这回)(?:请|想要|要|尽量|先|给我|说得|讲得|写得|总结|回答|回复|，|,| ){0,4}(?:详细|展开|简短|简洁|精简|长点|短点|例外|不按偏好|忽略偏好)", text):
        return 0
    return None


def retry_feedback(store, sid, text):
    """单条反馈只随同一回答的重写请求使用。"""
    if not re.fullmatch(r"(?:请)?(?:重写|再写一次|重新回答|再来一次|重来|再答一次)[。！!]?", text):
        return []
    row = store.db.execute("""SELECT m.id,m.role,m.content,f.rating,f.reason FROM messages m
        JOIN response_feedback f ON f.mid=m.id AND f.sid=m.sid WHERE m.sid=? AND m.role='assistant'
        ORDER BY m.id DESC LIMIT 1""", (sid,)).fetchone()
    if not row or not row['rating']:
        return []
    from memory.context import visible
    if not visible(store, sid, row) or store.rows(
        "SELECT 1 FROM messages WHERE sid=? AND id>? AND role='user' ORDER BY id LIMIT 1 OFFSET 1", sid, row['id']
    ):
        return []
    return [dict(row)]


def rules(store, text, coding=False):
    skip = exception(text)
    if skip == 0:
        return []
    return [
        r
        for r in active_preferences(store)
        if r["id"] != skip and (
            r["scene"] == "编程"
            if coding
            else r["scene"] == "全局"
            or re.search(SCENES.get(r["scene"], "(?!)"), text, re.I)
        )
    ][:6]


def applied(store, mid, rows):
    store.db.executemany(
        "INSERT OR IGNORE INTO rule_use VALUES(?,?,?)",
        [(mid, r["id"], r["revision"]) for r in rows],
    )


def rule_sources(store, mid):
    from identity import UserProfile

    used = store.rows("""SELECT p.id,p.scene,p.rule FROM rule_use u JOIN preferences p ON p.id=u.rule
        AND p.revision=u.revision WHERE u.mid=? AND p.enabled=1""", mid)
    if used:
        profile = UserProfile(store)
        for row in used:
            row['origin'] = profile.preference_source(row['id'])
    return used


def routes(app, store):
    improvement_signals.routes(app,store)
    @app.get("/api/experience")
    async def listing():
        invalidate(store)
        saved = store.rows(
            """SELECT p.*,count(u.mid) uses,count(f.mid) reviews,sum(CASE WHEN f.rating=1 THEN 1 ELSE 0 END) likes FROM preferences p LEFT JOIN rule_use u ON p.id=u.rule AND p.revision=u.revision LEFT JOIN response_feedback f ON f.mid=u.mid GROUP BY p.id ORDER BY p.id DESC"""
        )
        from identity import UserProfile
        profile = UserProfile(store)
        for item in saved:
            item["origin"] = profile.preference_source(item["id"])
        progress = store.rows(
            """SELECT s.id,s.title,p.until,(SELECT substr(content,1,100) FROM messages m JOIN progress_entries e ON m.id=e.mid WHERE e.sid=s.id AND m.role='user') last_goal,(SELECT sum(tokens) FROM pi_usage WHERE sid=s.id) tokens,(SELECT content FROM messages m WHERE m.sid=s.id AND m.role='tool' AND m.content LIKE 'Pi · 已写入%' ORDER BY id DESC LIMIT 1) receipt FROM sessions s LEFT JOIN topic_pause p ON p.sid=s.id WHERE p.sid IS NOT NULL OR EXISTS(SELECT 1 FROM progress_entries e WHERE e.sid=s.id) OR EXISTS(SELECT 1 FROM pi_sessions WHERE sid=s.id) ORDER BY s.id DESC LIMIT 12"""
        )
        from core.conversation import parent

        for entry in progress:
            entry["id"] = parent(store.db, entry["id"])
            entry["title"] = store.db.execute(
                "SELECT title FROM sessions WHERE id=?", (entry["id"],)
            ).fetchone()[0]
        return dict(
            saved=saved,
            proposals=improvement_signals.discover(store),
            skill_candidates=list(improvement_signals.recommendations(store)),
            skills=store.rows(
                """SELECT s.name,s.revision,count(u.mid) uses,count(f.mid) reviews,sum(CASE WHEN f.rating=1 THEN 1 ELSE 0 END) likes FROM skills s LEFT JOIN skill_use u ON s.name=u.name AND s.revision=u.revision LEFT JOIN response_feedback f ON f.mid=u.mid GROUP BY s.name ORDER BY uses DESC"""
            ),
            history=store.rows(
                "SELECT * FROM preference_history ORDER BY rule_id,revision DESC"
            ),
            methods=store.rows(
                "SELECT w.id,w.goal, count(*) periods FROM workflows w JOIN workflow_steps t ON w.id=t.flow WHERE w.state='完成' AND t.state='完成' GROUP BY w.id ORDER BY w.id DESC LIMIT 8"
            ),
            failures=store.rows(
                "SELECT w.goal,t.detail FROM workflows w JOIN workflow_steps t ON w.id=t.flow WHERE t.state='待核' ORDER BY w.id DESC LIMIT 8"
            ),
            schedule=store.rows(
                "SELECT due,text FROM jobs WHERE status='等待中' AND kind='reminder' ORDER BY due LIMIT 6"
            ),
            candidates=candidates(store),
            progress=progress,
            issues=store.rows(
                "SELECT reason,count(*) n FROM response_feedback f WHERE rating=-1 AND length(reason)>1 AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=f.sid) AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=f.sid) AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=f.sid AND archived=1) GROUP BY reason HAVING count(*)>=2 ORDER BY n DESC LIMIT 8"
            ),
        )

    @app.post("/api/experience")
    async def save(p: Preference):
        with store.db:
            store.db.execute("BEGIN IMMEDIATE")
            save_preference(store, p)
        store.audit(None, "场景偏好", "启用" if p.enabled else "停用")
        return True

    @app.post("/api/experience/{ident}/forget")
    async def forget_rule(ident: int, revision: int):
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT source FROM preferences WHERE id=? AND revision=?", (ident, revision)).fetchone()
            if not row:
                raise HTTPException(409, "规则版本已变化，请刷新")
            source = row["source"] or ""
            db.execute("DELETE FROM preferences WHERE id=?", (ident,))
            retire_source(store, source)
            store.audit(None, "忘记偏好", "已清除规则及版本，原聊天和旧备份保留")
        return True

    @app.post("/api/experience/{ident}/remove")
    async def remove(ident: int, revision: int):
        if not store.db.execute(
            "DELETE FROM preferences WHERE id=? AND revision=?", (ident, revision)
        ).rowcount:
            raise HTTPException(409, "规则版本已变化")
        store.audit(None, "移除偏好和版本记录", "保留原始证据")
        return True

    @app.post("/api/experience/{sid}/resume")
    async def resume(sid: int):
        store.db.execute("DELETE FROM topic_pause WHERE sid=?", (sid,))
        return True
