"""从本机结构化事件生成可撤销的建议，不向模型发送日志或工具输入。"""

import asyncio
from collections import defaultdict
import hashlib
import json
import re
import time

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, Field

from recall import signature
import skills
from core import quality_events

SCHEMA = (
    quality_events.SCHEMA
    + """
CREATE TABLE IF NOT EXISTS improvement_tasks(
 kind TEXT PRIMARY KEY, hits INTEGER, latest INTEGER, dismissed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS recipe_usage(
 id INTEGER PRIMARY KEY AUTOINCREMENT, stamp REAL, sid INTEGER, mid INTEGER, recipe TEXT,
 sample BLOB, ok INTEGER, elapsed INTEGER, source TEXT);
CREATE INDEX IF NOT EXISTS recipe_window ON recipe_usage(stamp);
CREATE TABLE IF NOT EXISTS recipe_dismissed(recipe TEXT PRIMARY KEY, latest INTEGER);
CREATE TRIGGER IF NOT EXISTS forget_recipe AFTER INSERT ON excluded BEGIN
 DELETE FROM recipe_usage WHERE source=new.digest;
END;
CREATE TRIGGER IF NOT EXISTS remove_recipe AFTER DELETE ON messages BEGIN
 DELETE FROM recipe_usage WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS revise_recipe AFTER UPDATE OF role,content ON messages BEGIN
 DELETE FROM recipe_usage WHERE mid=old.id;
END;
"""
)
TABLES = quality_events.TABLES | {
    "recipe_usage",
    "recipe_dismissed",
    "improvement_tasks",
}
SUGGESTIONS = {
    "接口异常": "核对服务异常的脱敏提示和重试路径，增加接口失败回归。",
    "路径检查": "复核路径意图、目标绑定及拒绝后的输入状态，保持逐次确认。",
    "记忆检索": "检查记忆来源失效与检索降级，增加命中和拒答对照。",
    "模型响应": "核对模型流式响应中断、超时和重试后的展示。",
    "工具执行": "复核工具参数校验、失败回执与恢复提示。",
    "子任务失败": "检查子任务超时与依赖失败隔离，验证已完成步骤不会重放。",
    "任务恢复": "复核中断恢复的预算和交付幂等性，检查重启后的执行记录。",
    "自改回退": "检查发布前后画面和版本校验，复现回滚原因。",
    "反复补充": "检查遗漏的关键信息，优先改澄清交互和技能输入，复测重复说明次数。",
    "回答负反馈": "检查回答的来源与事实一致性，补充独立回归样例。",
}


def discover(store):
    # 按运行标识去重。仅分类固定字段，避免把原始日志、路径和报错拼进改进请求。
    events = defaultdict(dict)
    private = {
        r[0]
        for r in store.db.execute(
            "SELECT sid FROM peers UNION SELECT sid FROM session_flags WHERE archived=1"
        )
    }

    def add(kind, trace, sid, stamp):
        if sid not in private:
            events[kind][trace] = max(int(stamp or 0), events[kind].get(trace, 0))

    for r in store.rows("""SELECT a.sid,a.action,a.result,strftime('%s',a.time) stamp FROM audit a
      WHERE datetime(a.time)>=datetime('now','-7 days') AND (a.action LIKE '请求 %' OR a.action='自改验证失败' OR a.action LIKE '服务回滚 %') ORDER BY id DESC LIMIT 3000"""):
        match = re.fullmatch(r"请求 ([0-9a-f]{12}) · 接口", r["action"])
        if match and re.search(r"HTTP 5\d\d", r["result"] or ""):
            add("接口异常", match[1], r["sid"], r["stamp"])
        elif r["action"] == "自改验证失败" or r["action"].startswith("服务回滚 "):
            add("自改回退", r["stamp"], r["sid"], r["stamp"])
    for row in store.rows(
        """SELECT m.sid,f.detail,strftime('%s',t.created) stamp FROM failure_details f JOIN messages m ON f.mid=m.id JOIN message_time t ON t.id=m.id WHERE datetime(t.created)>=datetime('now','-7 days') ORDER BY m.id DESC LIMIT 1500"""
    ):
        try:
            d = json.loads(row["detail"])
        except (ValueError, TypeError):
            continue
        if not isinstance(d, dict) or d.get("category") in (
            "审批超时",
            "策略限制",
            "预算或限流",
            "权限或范围",
            "服务配置",
            "目标不存在",
        ):
            continue
        kind = "记忆检索" if d.get("tool") in ("recall", "remember") else d.get("stage")
        if kind in ("记忆检索", "路径检查", "模型响应", "工具执行"):
            add(kind, str(d.get("id")), row["sid"], row["stamp"])
    for sid, trace, stamp in store.db.execute(
        "SELECT sid,trace,strftime('%s',created) FROM task_checkpoints WHERE state='失败' AND datetime(created)>=datetime('now','-7 days')"
    ):
        add("子任务失败", trace, sid, stamp)
    for sid, scope, stamp in store.db.execute(
        """SELECT e.sid,e.scope,strftime('%s',e.created) FROM execution_runs e LEFT JOIN task_recovery r ON e.scope=r.scope WHERE datetime(e.created)>=datetime('now','-7 days') AND (r.state='恢复失败' OR EXISTS(SELECT 1 FROM execution_trace t WHERE t.scope=e.scope AND t.state IN ('中断待核','未完成','失败')))"""
    ):
        add("任务恢复", scope, sid, stamp)
    for sid, mid, stamp in store.db.execute(
        "SELECT sid,mid,strftime('%s',created) FROM response_feedback WHERE rating=-1 AND datetime(created)>=datetime('now','-7 days')"
    ):
        add("回答负反馈", mid, sid, stamp)
    for event, stamp in store.db.execute(
        "SELECT id,stamp FROM quality_events WHERE scene='delegation' AND repeats>=2 AND stamp>=?",
        (time.time() - 7 * 86400,),
    ):
        add("反复补充", event, None, stamp)
    for kind in SUGGESTIONS:
        hits = events[kind]
        if len(hits) < (1 if kind == "自改回退" else 3):
            store.db.execute(
                "UPDATE improvement_tasks SET hits=0 WHERE kind=? AND hits>0", (kind,)
            )
            continue
        store.db.execute(
            """INSERT INTO improvement_tasks(kind,hits,latest) VALUES(?,?,?) ON CONFLICT(kind) DO UPDATE SET hits=excluded.hits,latest=excluded.latest""",
            (kind, len(hits), max(hits.values())),
        )
    return [
        dict(
            row,
            samples=sorted(events[row["kind"]].values(), reverse=True)[:3],
            proposal=SUGGESTIONS[row["kind"]],
            priority="优先核对"
            if row["kind"] in ("接口异常", "自改回退", "任务恢复")
            else "待核对",
        )
        for row in store.rows(
            "SELECT * FROM improvement_tasks WHERE hits>0 AND latest>dismissed ORDER BY hits DESC,latest DESC"
        )
        if row["kind"] in SUGGESTIONS
    ]


async def maintain(store, log):
    while True:
        try:
            discover(store)
            store.db.execute(
                "DELETE FROM recipe_usage WHERE stamp<?", (time.time() - 30 * 86400,)
            )
            from runtime import success
            success()
        except Exception as exc:
            log.error("改进建议汇总失败 %s", type(exc).__name__)
        await asyncio.sleep(60)


def recipe_id(recipe):
    head = recipe.split("\n", 1)[0]
    if head.startswith("transform-v1 "):
        try:
            data = json.loads(head.removeprefix("transform-v1 "))
            head = "transform-v1 " + data["expression"]
        except (ValueError, TypeError, KeyError):
            pass
    return hashlib.sha256(head.encode()).hexdigest()


def record(run, recipe, ok, started):
    mid = getattr(run, "goal_mid", None)
    if not mid or run.skill or not recipe:
        return
    text = run.request_text
    key = recipe_id(recipe)
    source = signature(f"会话 {run.sid} · 消息 {mid}", text)
    if run.store.rows("SELECT 1 FROM excluded WHERE digest=?", source):
        return
    sample = run.store.cipher.encrypt(recipe.encode()) if ok else None
    run.store.db.execute(
        "INSERT INTO recipe_usage(stamp,sid,mid,recipe,sample,ok,elapsed,source) VALUES(?,?,?,?,?,?,?,?)",
        (
            time.time(),
            run.sid,
            mid,
            key,
            sample,
            ok,
            int((time.monotonic() - started) * 1000),
            source,
        ),
    )


def recommendations(store):
    rows = store.rows(
        """SELECT recipe,count(*) runs,sum(ok) successes,count(DISTINCT CASE WHEN ok THEN sid END) sessions,max(id) latest,max(CASE WHEN ok THEN id END) example,round(avg(elapsed)) ms FROM recipe_usage u WHERE stamp>=?
        AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=u.sid AND archived=1)
        AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=u.sid)
        AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=u.sid)
        GROUP BY recipe HAVING successes>=3 AND sessions>=2 AND successes*5>=runs*4 ORDER BY successes DESC""",
        time.time() - 30 * 86400,
    )
    known = {recipe_id(r[0]) for r in store.db.execute("SELECT body FROM skills")}
    for row in rows:
        key = row["recipe"]
        if key in known or store.rows(
            "SELECT 1 FROM recipe_dismissed WHERE recipe=? AND latest>=?",
            key,
            row["latest"],
        ):
            continue
        try:
            sample = store.db.execute(
                "SELECT sample FROM recipe_usage WHERE id=?", (row["example"],)
            ).fetchone()[0]
            recipe = store.cipher.decrypt(sample).decode()
        except (InvalidToken, UnicodeError, TypeError):
            continue
        if store.clean(recipe) != recipe or recipe_id(recipe) != key:
            continue
        yield dict(
            row, body=recipe, version=hashlib.sha256(recipe.encode()).hexdigest()
        )


class Choice(BaseModel):
    latest: int
    name: str = Field("", max_length=40)
    version: str = ""


def routes(app, store):
    quality_events.routes(app, store)

    @app.post("/api/improvements/{kind}/dismiss")
    async def dismiss(kind: str, choice: Choice):
        if not store.db.execute(
            "UPDATE improvement_tasks SET dismissed=latest WHERE kind=? AND latest=?",
            (kind, choice.latest),
        ).rowcount:
            raise HTTPException(409, "建议已更新")
        return True

    @app.post("/api/skill-candidates/{key}")
    async def choose(key: str, choice: Choice):
        row = next((r for r in recommendations(store) if r["recipe"] == key), None)
        if (
            not row
            or row["latest"] != choice.latest
            or row["version"] != choice.version
        ):
            raise HTTPException(409, "候选已变化，请刷新")
        if choice.name:
            if not re.fullmatch(r"[\w-]{1,40}", choice.name):
                raise HTTPException(400, "名称只允许汉字、字母、数字、下划线和短横线")
            return skills.save_skill(
                store,
                skills.Skill(
                    name=choice.name,
                    phrase="/运行技能 " + choice.name,
                    body=row["body"],
                ),
                tested=True,
            )
        store.db.execute(
            "INSERT OR REPLACE INTO recipe_dismissed VALUES(?,?)", (key, choice.latest)
        )
        return True
