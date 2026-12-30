"""只在本机核对使用帮助，查询不执行联网、试调用、项目命令或修改用户偏好。"""

import json
import re
import time
from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core import (
    affordances as a,
    capabilities,
    conversation,
    help_intent,
    model_roles,
    quality_events,
)
from memory.context import visible

SCHEMA = """
CREATE TABLE IF NOT EXISTS help_turns(
 mid INTEGER PRIMARY KEY,sid INTEGER NOT NULL,answer INTEGER UNIQUE,capability TEXT NOT NULL,
 observed REAL NOT NULL,source TEXT NOT NULL, card TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS help_session ON help_turns(sid,mid);
CREATE TABLE IF NOT EXISTS help_evidence(mid INTEGER,event_id TEXT,PRIMARY KEY(event_id,mid));
CREATE TRIGGER IF NOT EXISTS forget_help_event AFTER DELETE ON decision_events BEGIN
 DELETE FROM help_turns WHERE mid IN (SELECT mid FROM help_evidence WHERE event_id=old.event_id);
END;
CREATE TRIGGER IF NOT EXISTS remove_help_link AFTER DELETE ON help_turns BEGIN
 DELETE FROM help_evidence WHERE mid=old.mid;
END;
CREATE TRIGGER IF NOT EXISTS help_source_excluded AFTER INSERT ON excluded BEGIN
 DELETE FROM help_turns WHERE source=new.digest;
END;
CREATE TRIGGER IF NOT EXISTS help_message_removed AFTER DELETE ON messages BEGIN
 DELETE FROM help_turns WHERE mid=old.id OR answer=old.id;
END;
CREATE TRIGGER IF NOT EXISTS help_message_changed AFTER UPDATE OF content,sid,role ON messages BEGIN
 DELETE FROM help_turns WHERE mid=old.id OR answer=old.id;
END;
CREATE TRIGGER IF NOT EXISTS help_session_removed AFTER DELETE ON sessions BEGIN
 DELETE FROM help_turns WHERE sid=old.id;
END;
"""


class Inspect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    help_id: str = Field(max_length=48)
    sid: int = Field(default=0, ge=0)
    provider: str = Field(
        default="offline",
        pattern=r"^(?:auto|main|offline|openai|ollama|profile:[1-9]\d{0,8})$",
    )
    quick_reads: bool | None = None
    ask_extra_memory: bool | None = None
    help_event_id: str = Field(default="", max_length=100)
    help_mid: int = Field(default=0, ge=0, le=2**63 - 1)


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    help_id: str = Field(max_length=48)
    outcome: Literal["opened", "failed", "returned"]


def fact(label, value):
    return dict(label=label, value=str(value))


def action(ident, label, ref=None):
    return dict(id=ident, label=label, **({"ref": ref} if ref is not None else {}))


def preference(value):
    return "未报告，状态未知" if value is None else "已开启" if value else "未开启"


def previous(store, sid):
    if not sid:
        return "", None
    row = store.db.execute(
        """SELECT m.id,m.role,m.content,h.capability FROM messages m LEFT JOIN help_turns h ON h.mid=m.id AND h.sid=m.sid
        WHERE m.sid=? AND m.role IN ('user','help_question','path_question') ORDER BY m.id DESC LIMIT 1""",
        (sid,),
    ).fetchone()
    if row and row["role"] == "help_question":
        return row["capability"] or "", row["id"]
    if row and row["role"] == "path_question":
        return a.FILES, row["id"]
    if not row or row["role"] != "user" or not visible(store, sid, row):
        return "", None
    return row["capability"] or help_intent.classify(row["content"]), row["id"]


PRODUCT = "product.resume"
RESUME = re.compile(
    r"(?:那继续吧|继续刚才的事|回到刚才的任务|接着刚才的|继续原任务)[。！!]*"
)


def return_to_task(store, sid):
    """只带回当前会话的可见候选，不重新发起查询，也不复用原批准。"""
    from core import product_advice
    from core.turn_request import general_recommendation

    sources = []
    rows = store.rows(
        """SELECT id,role,content FROM messages WHERE sid=? AND
        (role IN ('user','assistant','partial','error','path_question') OR
         (role='notice' AND content='[已删除]')) ORDER BY id DESC LIMIT 6""",
        sid,
    )
    for reply, question in zip(rows, rows[1:]):
        if question["role"] in ("notice", "path_question") or reply["role"] in (
            "notice",
            "path_question",
        ):
            break
        if (
            reply["role"] == "assistant"
            and question["role"] == "user"
            and general_recommendation(question["content"])
        ):
            if not all(visible(store, sid, m) for m in (reply, question)):
                break
            names = product_advice.models(store.clean(reply["content"]))
            if names:
                sources.append((reply["id"], names))
                if len(sources) == 2:
                    break
        if question["role"] == "user" and not re.search(
            "价格|比价|报价|多少钱|哪款|推荐", question["content"]
        ):
            break
    if not sources:
        return None
    multiple = len(sources) > 1
    return dict(
        id=PRODUCT,
        title="继续选购",
        path="当前对话 → 推荐候选",
        observed_at=time.time(),
        summary=(
            "找到两条推荐，请选择要继续的那一条。"
            if multiple
            else "回到刚才的推荐。候选有" + "、".join(sources[0][1]) + "。"
        )
        + "尚未重新查询价格。选择后只填入草稿，编辑后手动发送。",
        actions=[
            action(
                "editSearch",
                f"消息 #{mid} · {'、'.join(names)}" if multiple else "编辑后搜索",
                names[0] + " 最新价格",
            )
            for mid, names in sources
        ],
        facts=[
            fact(f"本会话推荐 · 消息 #{mid}", "、".join(names))
            for mid, names in sources
        ],
        source_ids=[mid for mid, _ in sources],
    )


def same_recommendations(current, saved) -> bool:
    return bool(
        current
        and current["source_ids"] == saved.get("source_ids")
        and current["facts"] == saved.get("facts")
    )


def resolve(store, c):
    explicit = c.help_id or c.help_event_id
    if (
        not c.unified
        or c.attachments
        or c.project
        or c.literal
        or c.answer_only
        or c.resume
        or c.continuation
        or c.review
        or c.simulate
        or c.origin_sid
        or c.server_path
    ):
        if explicit:
            raise HTTPException(400, "本机帮助不能同时附带执行请求")
        return ""
    if c.help_id and c.help_id not in a.CATALOG:
        raise HTTPException(422, "未知功能")
    if explicit:
        return c.help_id or a.NETWORK
    if not c.text or c.text.startswith("/") or len(c.text) > 160:
        return ""
    kind = help_intent.classify(c.text)
    if kind:
        return kind
    if not c.sid:
        return ""
    if RESUME.fullmatch(c.text.strip()):
        prior, mid = previous(store, c.sid)
        if prior and store.rows("SELECT 1 FROM help_turns WHERE mid=?", mid):
            return prior
    if help_intent.FOLLOW.fullmatch(
        re.sub(r"\s+", "", c.text.lower()).rstrip("。！？!?")
    ) or help_intent.EVENT.search(c.text):
        prior, mid = previous(store, c.sid)
        if prior == PRODUCT:
            prior = ""
        last = recent(store, c.sid, mid) if mid and not prior else []
        if last and not prior:
            prior = last[0]["capability_id"]
        if re.fullmatch(
            r"(?:刚才|刚刚|上次)?(?:为什么|为啥|为何|怎么)还?要确认[？?。]*",
            c.text.strip(),
        ):
            return a.NETWORK
        return help_intent.classify(c.text, prior, bool(last or prior))
    return ""


def recent(store, sid, mid=None, event_id=""):
    if not sid:
        return []
    from core import decision_events

    events = decision_events.recent(store, sid, event_id=event_id or None)
    return [e for e in events if event_id or mid is None or e.get("mid") == mid]


def project(store):
    from pi_bridge import workspace, executable

    configured = workspace.BASE in workspace.projects(store.root).values()
    try:
        executable()
        pi = "找到 Pi 可执行文件，未启动或验证模型"
    except ValueError:
        pi = "未找到 Pi，当前不能启动项目核对"
    if configured:
        summary = "已配置 Linger 自身项目。普通工作区与源码目录分开。可用 /项目 发起实现核对，读取前仍需授权。"
    else:
        summary = "未配置 Linger 自身项目。普通工作区不代表应用源码。请由部署者核对 LINGER_PI_PROJECTS，不会改用其他项目。"
    return dict(
        summary=summary,
        facts=[
            fact("启动时构建", quality_events.BUILD),
            fact("前端", "web/ · 页面、入口和静态组件"),
            fact("后端", "app.py、agent.py 和 core/ · 服务与业务规则"),
            fact("个人工作区", "资料库中的 workspace/，用于用户文件"),
            fact("项目执行器", pi),
            fact("版本边界", "当前磁盘与运行版本可能不同，尚未核对本版本实现。"),
        ],
        actions=(
            [action("sourceCheck", "核对本版本实现")]
            if configured and pi.startswith("找到")
            else []
        )
        + [action("selfProject", "查看项目说明")],
    )


def files(store, sid):
    from core.local_files import permissions

    binding = conversation.current(store.db, sid)
    key = binding["sid"] if binding else sid
    record = store.session_roots.get(key)
    remaining = record[2] - time.monotonic() if record else 0
    if remaining > 0:
        scope = "单个文件" if record[0].single else "指定目录"
        status = f"当前会话已授权{scope}，剩余约 {int(remaining)+1} 秒。实际访问前还要核对目标。"
    elif record:
        status = "会话目录授权已过期，需要重新授权。"
    else:
        status = "当前会话未授权目录，其他对话的授权不会自动继承。"
    try:
        count = f"{len(permissions(store))} 条有效期内的配置，未扫描或核对磁盘目标"
    except ValueError:
        count = "本机配置不可读，状态未知"
    return dict(
        summary=status + " 可信目录不授予模型读取、写入或外发权限。",
        facts=[
            fact("可信目录", count),
            fact("会话授权", "有效期 30 分钟，重启失效。可说“撤销目录授权”。"),
        ],
    )


def models(store, provider):
    requested = provider
    if provider in ("main", "auto"):
        provider = model_roles.selected(store, "main")
    if provider in ("offline", "session") or not store.provider_kind(provider):
        return dict(
            summary="当前为离线模式或未选择有效模型。请选择模型后再查看工具测试。"
        )
    target = capabilities.target(store, provider)
    checks = {
        r["capability"]: r
        for r in store.rows(
            "SELECT capability,passed,stamp FROM capability_checks WHERE provider=? AND target=?",
            provider,
            target,
        )
    }
    facts = [
        fact(
            "核对对象",
            (
                "自动路由的主力配置，实际接收方按任务选择 · "
                if requested == "auto"
                else ""
            )
            + provider,
        )
    ]
    labels = []
    for key, name in [
        ("chat", "聊天"),
        ("tools", "工具调用"),
        ("schema", "结构化输出"),
    ]:
        row = checks.get(key)
        status = "未测试"
        if row:
            status = "测试通过" if row["passed"] else "测试失败"
            facts.append(
                fact(
                    name,
                    datetime.fromtimestamp(row["stamp"]).strftime("%Y-%m-%d %H:%M")
                    + " · "
                    + status,
                )
            )
        labels.append(name + status)
    if not checks and provider == "openai" and not store.secret:
        labels.insert(0, "未配置云端密钥")
    return dict(
        summary="，".join(labels)
        + "。仅展示当前配置的历史记录，未发起连接。主动测试可能计费。",
        facts=facts,
    )


STATES = {
    "pending": "等待确认",
    "approved": "已批准，未确认完成",
    "rejected": "已拒绝，未执行",
    "expired": "确认已失效，执行结果待核实",
    "cancelled": "已取消",
    "running": "已开始",
    "completed": "执行完成",
    "failed": "执行失败",
    "unknown": "结果待核实",
    "queued": "已排队",
    "partial": "部分完成",
}


def evidence(store, req, text):
    if req.help_event_id:
        return recent(store, req.sid, event_id=req.help_event_id)
    if (
        req.help_mid
        or not help_intent.EVENT.search(text)
        or not re.search("刚才|上次|之前|为什么|怎么还|为何|刚刚|这种|为啥|那次", text)
    ):
        return []
    # 连续追问沿用原卡的引用。新操作没有证据时，不能拿更早的事件补位。
    anchor = store.db.execute(
        """SELECT id,sid,role,content FROM messages
            WHERE (sid=? OR sid IN (SELECT child FROM conversation_projects WHERE parent=?))
              AND (role IN ('user','path_question') OR (role='notice' AND content='[已删除]'))
            ORDER BY id DESC LIMIT 1""",
        (req.sid, req.sid),
    ).fetchone()
    if not anchor or anchor["role"] == "notice":
        return []
    if anchor["role"] == "user" and not visible(store, anchor["sid"], anchor):
        return []
    _, mid = previous(store, req.sid)
    rows = recent(store, req.sid, anchor["id"])
    if mid and mid > anchor["id"]:
        refs = store.rows("SELECT event_id FROM help_evidence WHERE mid=?", mid)
        if refs:
            ids = {r["event_id"] for r in refs}
            rows = [r for r in rows if r["event_id"] in ids]
            if len(rows) != len(ids):
                return []
    if req.help_id != a.NETWORK:
        rows = [r for r in rows if r["capability_id"] == req.help_id]
    elif re.search("搜索|联网|网页|免确认", text):
        rows = [r for r in rows if r["capability_id"] == a.NETWORK]
    return rows[:2]


def network(req):
    return dict(
        summary=f"当前浏览器{preference(req.quick_reads)}，我没有修改设置。只有本轮原文中的非敏感搜索词和直接提供的合规公开 HTTPS 原链接可免确认。补用上文、访问新链接和读取文件仍需核对。"
    )


def memory(req):
    state = preference(req.ask_extra_memory)
    return dict(
        summary=f"额外历史分享提示{state}。普通云端问答可能使用当前对话、核心笔记和相关个人资料。此开关只控制补充额外历史时是否先询问，关闭会跳过额外分享。",
        facts=[
            fact("本次查询", "本机完成，未向模型发送资料"),
            fact("历史发送范围", "没有逐项回执时不能判定实际发送了哪些内容"),
        ],
    )


def validate_session(store, sid):
    if sid and (
        conversation.parent(store.db, sid) != sid
        or not store.rows(
            "SELECT 1 FROM sessions WHERE id=? AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=?)",
            sid,
            sid,
        )
    ):
        raise HTTPException(404, "当前对话不可用")


def diagnostic(store, req, text):
    from core import help_diagnostics

    return help_diagnostics.describe(store, req.sid, req.help_id, text)


def file_status(store, req, text):
    from core import file_access

    result = files(store, req.sid)
    if re.search("支持|可以|能不能", text):
        result["facts"].append(fact("文件能力", file_access.description()))
    return result


# 所有读取器在代码中显式绑定。请求不能指定函数、文件或路由。
READERS = {
    a.NETWORK: lambda store, req, text: network(req),
    a.MEMORY: lambda store, req, text: memory(req),
    a.PROJECT: lambda store, req, text: project(store),
    a.FILES: file_status,
    a.MODELS: lambda store, req, text: models(store, req.provider),
    a.REMINDERS: diagnostic,
    a.FOLLOWUP: diagnostic,
    a.GOALS: diagnostic,
}


def overview(key):
    choices = (
        a.ENTRIES
        if key == "catalog"
        else (a.CATALOG[a.REMINDERS], a.CATALOG[a.FOLLOWUP])
    )
    return dict(
        id=key,
        title="功能目录",
        path="设置",
        summary=(
            "可以在本机查看这些功能和实际状态。"
            if key == "catalog"
            else "你想调整提醒的静默时间，还是停止某个话题的跟进？"
        )
        + "\n"
        + "\n".join(x.path for x in choices),
        facts=[fact("范围", "仅查看，未改变设置")],
        actions=[action(x.target, x.title) for x in choices],
        observed_at=time.time(),
    )


def inspect(store, req, text="", *, measure=True):
    started = time.monotonic()
    validate_session(store, req.sid)
    key = req.help_id
    if key != a.GOALS and RESUME.fullmatch(text.strip()) and not req.help_event_id:
        return return_to_task(store, req.sid) or dict(
            id=PRODUCT,
            title="返回原任务",
            path="当前对话",
            observed_at=time.time(),
            summary="没有找到可直接恢复的候选。请回到原消息核对，未重新执行操作。",
            actions=[],
            facts=[],
            source_ids=[],
        )
    if key in ("catalog", "quiet_choice"):
        return overview(key)
    item = a.CATALOG.get(key)
    if not item:
        raise HTTPException(422, "未知功能")
    events = evidence(store, req, text)
    if len(events) == 1:
        key = (
            events[0]["capability_id"]
            if events[0]["capability_id"] in a.CATALOG
            else key
        )
        item = a.CATALOG[key]
    if len(events) > 1:
        result = dict(
            summary="有多次操作，想核对哪一次？",
            actions=[
                action(
                    "event",
                    f"{datetime.fromtimestamp(e['stamp']):%m-%d %H:%M:%S} · {e['tool']}",
                    e["event_id"],
                )
                for e in events[:2]
            ],
        )
    else:
        result = READERS[key](store, req.model_copy(update={"help_id": key}), text)
    actions = result.get("actions") or [action(item.target, "查看" + item.title)]
    facts = result.get("facts", []) + [
        fact("范围", item.scope),
        fact("修改方式", item.control),
    ]
    summary = result["summary"]
    if len(events) == 1:
        event = events[0]
        state = STATES.get(event["state"], "结果待核实")
        summary = event["reason"] + " 当时的操作" + state + "。" + summary
        if event["state"] in ("unknown", "expired"):
            summary += "请先核对操作记录，避免重复执行。"
        facts.extend(
            [
                fact("当时决定", state),
                fact(
                    "发生时间",
                    datetime.fromtimestamp(event["stamp"]).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                ),
                fact("规则版本", event["rule_version"]),
            ]
        )
        if key == a.NETWORK:
            facts.append(fact("当时免确认", preference(event.get("quick_reads"))))
            if event["tool"] == "search" and event["state"] not in (
                "unknown",
                "expired",
            ):
                actions.append(action("editSearch", "编辑后搜索"))
    elif not events and (
        req.help_event_id
        or (
            key == a.NETWORK
            and re.search("刚才|刚刚|上次|那次|之前|为什么|为何|怎么还|为啥", text)
        )
    ):
        summary = "没有可核对的当时记录，具体原因未知。" + summary
    if key == a.NETWORK:
        for btn in actions:
            if btn["id"] == item.target:
                btn["label"] = "查看联网确认设置"
    if item.path not in summary:
        summary += "\n\n" + item.path
    if key == a.PROJECT and previous(store, req.sid)[0] == a.NETWORK:
        actions = [action("quickReads", "查看联网确认设置")] + actions
        summary += f"。联网设置在{a.CATALOG[a.NETWORK].path}，本轮{preference(req.quick_reads)}。"

    if (len(events) == 1 and events[0]["state"] in ("unknown", "expired")) or (
        re.search("为什么|为何|刚才", text) and key == a.NETWORK
    ):
        if not any(btn["id"] == "audit" for btn in actions):
            actions.append(action("audit", "查看操作记录"))
    if measure:
        quality_events.record(
            store,
            "help." + key,
            "inspected",
            elapsed_ms=(time.monotonic() - started) * 1000,
        )
    return dict(
        id=key,
        title=item.title,
        path=item.path,
        summary=summary,
        facts=facts,
        actions=actions,
        observed_at=time.time(),
        build=quality_events.BUILD,
        event_refs=[e["event_id"] for e in events[:2]],
    )


def answer(store, c, key):
    req = Inspect(
        help_id=key,
        sid=c.sid,
        provider=c.provider,
        help_event_id=c.help_event_id,
        **{
            k: getattr(c, k)
            for k in ("quick_reads", "ask_extra_memory")
            if k in c.model_fields_set
        },
    )
    return inspect(store, req, c.text)


def remember(run):
    from recall import signature

    card = run.help_card
    card["mid"] = run.goal_mid
    refs = card.get("event_refs", [])
    if any(not recent(run.store, run.sid, event_id=ident) for ident in refs):
        return
    run.store.db.execute(
        "INSERT OR IGNORE INTO help_turns VALUES(?,?,?,?,?,?,?)",
        (
            run.goal_mid,
            run.sid,
            run.partial_id,
            card["id"],
            card["observed_at"],
            signature(f"会话 {run.sid} · 消息 {run.goal_mid}", run.request_text),
            json.dumps(card, ensure_ascii=False),
        ),
    )

    run.store.db.executemany(
        "INSERT OR IGNORE INTO help_evidence VALUES(?,?)",
        [(run.goal_mid, ident) for ident in refs],
    )


def history(store, sid, rows):
    refs = {
        r["answer"]: r
        for r in store.rows(
            "SELECT answer,capability,observed,card FROM help_turns WHERE sid=?", sid
        )
    }
    current = (
        return_to_task(store, sid)
        if any(r["capability"] == PRODUCT for r in refs.values())
        else None
    )
    for row in rows:
        ref = refs.get(row["id"])
        if not ref:
            continue
        item = a.CATALOG.get(ref["capability"])
        if item or ref["capability"] in ("catalog", "quiet_choice", PRODUCT):
            saved = json.loads(ref["card"])
            if ref["capability"] == PRODUCT and not same_recommendations(
                current, saved
            ):
                continue
            if any(
                not recent(store, sid, event_id=i) for i in saved.get("event_refs", [])
            ):
                continue
            row["help_card"] = saved
            if not item:
                continue
            if item.id == a.NETWORK or (
                item.id == a.PROJECT and a.CATALOG[a.NETWORK].path in row["content"]
            ):
                row["open_read_settings"] = True


def routes(app, store):
    @app.get("/api/help/catalog")
    async def listing():
        return a.catalog()

    @app.post("/api/help/inspect")
    async def lookup(req: Inspect):
        text = ""
        if req.help_mid:
            # 从本会话的原提问重建筛选条件，禁止刷新时跨到其他目标或后来的审批。
            row = store.db.execute(
                """SELECT m.content,h.card FROM help_turns h JOIN messages m
              ON m.id=h.mid AND m.sid=h.sid AND m.role='help_question'
              WHERE h.mid=? AND h.sid=? AND h.capability=?""",
                (req.help_mid, req.sid, req.help_id),
            ).fetchone()
            if not row:
                raise HTTPException(409, "原帮助记录已变化，请重新提问")
            saved = json.loads(row["card"])
            if req.help_id == PRODUCT:
                validate_session(store, req.sid)
                current = return_to_task(store, req.sid)
                if req.help_event_id or not same_recommendations(current, saved):
                    raise HTTPException(409, "推荐来源已变化，请重新选择原消息")
                return current
            refs = saved.get("event_refs", [])
            if req.help_event_id and req.help_event_id not in refs:
                raise HTTPException(409, "操作与当前帮助卡不匹配")
            if not req.help_event_id and len(refs) == 1:
                req = req.model_copy(update={"help_event_id": refs[0]})
            if req.help_id in (a.REMINDERS, a.GOALS, a.FOLLOWUP):
                text = row["content"]
        return inspect(store, req, text)

    @app.post("/api/help/feedback")
    async def feedback(req: Feedback):
        if req.help_id in ("catalog", "quiet_choice", PRODUCT):
            return True
        if req.help_id not in a.CATALOG:
            raise HTTPException(422, "未知功能")
        quality_events.record(store, "help." + req.help_id, req.outcome)
        return True
