import asyncio
import logging
import time
import os
import re
import secrets
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl

from core import local_files, json_lines, file_access, self_help, decision_events
import assistant_feed
import discovery
import json
import identity
import live
import pi_bridge
from pi_bridge import improvement, history as project_history, paths
from core import capabilities, receipts, report_sources, model_roles, workflows, experience, execution, intent, plan_review, conversation, continuity as progress, state_machines
from memory import graph, rerank, embeddings, service_profiles
from memory import facts, forget, summaries
import stage3
import stage4
from agent import Run, dump, memory_request as agent_memory_request
from jobs import Jobs
from presence import Presence
from stage2 import lifecycle, routes
from storage import Store, now as db_time

BASE = Path(__file__).parent


class Config(BaseModel):
    provider: Literal["openai", "ollama"]
    model: str = Field(pattern=r"^[\w.:/-]{1,100}$")
    base_url: HttpUrl | None = None
    key: str | None = Field(None, max_length=512)


PROVIDER = r"^(?:offline|openai|ollama|profile:[1-9]\d*)$"
MODEL_PROVIDER = r"^(?:openai|ollama|profile:[1-9]\d*)$"


class Probe(BaseModel):
    capability: Literal["chat","schema","tools"] = "chat"
    revision: str = ""
    provider: str = Field(pattern=PROVIDER)
    simulate: bool = False


class Chat(BaseModel):
    help_id: str = Field(default="",max_length=48)
    help_event_id: str = Field(default="",max_length=100)
    quick_reads: bool = False
    ask_extra_memory: bool = False
    unified: bool = False
    auto_route: bool = False
    literal: bool = False
    server_path: bool = False
    review: plan_review.Review | None = None
    answer_only: bool = False
    receipts: list[str] = Field(default_factory=list, max_length=4)
    continuation: str = Field(default="", max_length=128)
    origin_sid: int = Field(0,ge=0)
    evidence: list[str] = Field(default_factory=list, max_length=4)
    project: str = Field(default="", pattern=r"^(?:[a-f0-9]{16})?$")
    simulate: bool = False
    provider: str = Field(
        pattern=r"^(?:auto|main|offline|openai|ollama|profile:[1-9]\d*)$"
    )
    routing_revision: str = Field(default="", max_length=64)
    text: str = Field(default="", max_length=8000)
    sid: int = 0
    resume: int = Field(0, ge=0)
    length: int = Field(0, ge=0)
    attachments: list[int] = Field(default_factory=list, max_length=8)


class Profile(BaseModel):
    id: int | None = Field(None, ge=1)
    name: str = Field(min_length=1, max_length=40)
    kind: Literal["openai", "ollama"]
    model: str = Field(pattern=r"^[\w.:/-]{1,100}$")
    base_url: HttpUrl | None = None
    key: str | None = Field(None, max_length=512)


class Rating(BaseModel):
    mid: int = Field(ge=1)
    rating: Literal[-1, 0, 1]
    reason: str = Field("", max_length=300)


class Note(BaseModel):
    name: str
    content: str = Field(max_length=12000)
    original: str


class Decision(BaseModel):
    token: str
    accept: bool
    unattended: bool = False
    offline: bool = False


def create_app(root=None):
    db = Store(root or os.getenv("LINGER_DATA", BASE / "data"))
    import runtime
    with runtime.owner(db.root):
        decision_events.restart(db)
        jobs = Jobs(db)
    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifecycle(jobs)
    )
    presence = jobs.presence = Presence(app)
    from agent import missing_tools

    if missing_tools():
        db.audit(None, "启动自检", "缺失核心工具 · " + ",".join(missing_tools()))
    routes(app, jobs)
    from core import calendar_local
    calendar_local.routes(app, db)
    self_help.routes(app, db)
    facts.routes(app, db)
    summaries.routes(app, db)
    model_roles.routes(app, db)
    rerank.routes(app, db)
    embeddings.routes(app, db)
    workflows.routes(app, jobs)
    report_sources.routes(app, db)
    experience.routes(app, db)
    execution.routes(app, db)
    receipts.routes(app, db)
    decision_events.routes(app, db)
    intent.routes(app, db)
    plan_review.routes(app, db)
    progress.routes(app, db)
    graph.routes(app, db)
    stage3.routes(app, jobs)
    from core import recovery
    recovery.routes(app, db)
    active = {}
    app.state.active_chats = active
    app.state.turn_finished = asyncio.Event()
    app.state.proactive_ready = ""
    forget.routes(app, db, active)
    improvement.routes(app, db, active)
    from pi_bridge import canary
    canary.routes(app,db,active)
    app.state.server_errors=0
    project_history.routes(app, db)
    paths.routes(app,db)
    local_files.routes(app,db)
    assistant_feed.routes(app, db, active)
    stage4.routes(app, jobs, active)
    identity.routes(app, jobs, active)
    live.routes(app, db)
    discovery.routes(app, jobs)
    from core import news_watch
    news_watch.routes(app, jobs)

    @app.middleware("http")
    async def local(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if (
            not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d+)?", host)
            or (origin and origin != "http://" + host)
            or (
                request.url.path.startswith("/api/")
                and request.headers.get("x-linger") != "1"
            )
        ):
            return Response(status_code=403)
        request.state.trace = secrets.token_hex(6)
        started = time.monotonic()
        is_api = request.url.path.startswith('/api/')
        try:
            response = await call_next(request)
        except Exception as exc:
            if not is_api:
                raise
            logging.getLogger(__name__).error(
                '请求 %s 处理失败 (%s)', request.state.trace, type(exc).__name__
            )
            response = JSONResponse(
                {'detail': '本机服务处理失败，请先核对操作结果再重试。'}, status_code=500
            )
        if is_api and response.status_code >= 500:
            app.state.server_errors+=1
        if is_api and response.status_code >= 400:
            # 只记录注册的路由模板，未知地址、请求参数及异常原文均不进入日志。
            route = getattr(request.scope.get('route'), 'path', '未知接口')
            elapsed = int((time.monotonic() - started) * 1000)
            try:
                db.audit(None, f'请求 {request.state.trace} · 接口',
                         f'{route} · HTTP {response.status_code} · {elapsed} ms')
            except Exception:
                logging.getLogger(__name__).error('请求 %s 诊断记录写入失败', request.state.trace)
        response.headers['X-Linger-Request']=request.state.trace
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        if request.url.path == "/diagram.html":
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
            )
        return response

    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({'detail': '输入格式不正确，请核对必填项和字段格式。'}, status_code=422)

    @app.get("/api/workspace/files")
    async def workspace_files():
        from tools import file_path
        result = []
        for entry in db.workspace.iterdir():
            try:
                path = file_path(db, entry.name)
                if path.is_file() and db.clean(entry.name) == entry.name:
                    with path.open(encoding="utf8") as source:
                        body = source.read(5001)
                    if len(body)<=5000 and "\x00" not in body:
                        result.append(entry.name)
            except (ValueError, OSError):
                continue
        return sorted(result)

    @app.get("/api/home")
    async def home():
        return dict(
            self_project=next((k for k,v in pi_bridge.workspace.projects(db.root).items() if v == pi_bridge.workspace.BASE), None),
            projects={key: str(path) for key, path in pi_bridge.workspace.projects(db.root).items()},
            sessions=db.rows(
                """SELECT s.*,p.project,d.path AS server_path,coalesce(f.pinned,0) pinned,coalesce(f.archived,0) archived,
                s.title=(SELECT substr(m.content,1,28) FROM messages m
                         WHERE m.sid=s.id AND m.role='user' ORDER BY m.id LIMIT 1) automatic
                FROM sessions s LEFT JOIN conversation_focus cf ON cf.parent=s.id LEFT JOIN pi_sessions p ON coalesce(cf.child,s.id)=p.sid LEFT JOIN pi_paths d ON d.sid=p.sid LEFT JOIN session_flags f ON s.id=f.sid WHERE NOT EXISTS(SELECT 1 FROM conversation_projects x WHERE x.child=s.id) ORDER BY pinned DESC,s.id DESC"""
            ),
            settings=db.settings(),
            profiles=db.profiles(),
            rerank_profiles=rerank.profiles(db),
            embedding_profiles=service_profiles.profiles(db,"embedding"),
            model_roles=model_roles.settings(db),
            features=["source_reviews", "action_receipts", "capability_checks"],
            notes=db.notes(),
            latest=db.db.execute(
                "SELECT coalesce(max(id),0) FROM activity_items"
            ).fetchone()[0],
        )

    @app.get("/api/history/{sid}")
    async def history(sid: int):
        rows = db.rows(
            "SELECT h.id,h.role,h.content,d.card,mm.provider AS meta_provider,mm.label AS meta_label,fd.detail AS failure FROM chat_history h LEFT JOIN failure_details fd ON fd.mid=h.id LEFT JOIN decisions d ON d.mid=h.id LEFT JOIN message_meta mm ON mm.mid=h.id WHERE h.sid=? OR h.sid IN (SELECT child FROM conversation_projects WHERE parent=?) ORDER BY h.id",
            sid,sid,
        )
        help_messages = {item["result"] for item in db.rows(
            "SELECT result FROM audit WHERE sid=? AND action='查询联网确认设置'", sid
        )}
        previous_user = None
        self_help.history(db, sid, rows)
        for row in rows:
            if row["role"] in ("help_question", "help_result"):
                row["role"] = "user" if row["role"] == "help_question" else "assistant"
            if row["role"] == "user":
                previous_user = str(row["id"])
            elif row["role"] == "assistant":
                if previous_user in help_messages and row["meta_provider"] == "offline":
                    row["open_read_settings"] = True
                previous_user = None
            if row["role"] in ("path_question", "path_result"):
                row["role"] = "user" if row["role"] == "path_question" else "assistant"
            if detail := row.pop("failure"):
                row["failure"] = json.loads(detail)
            card = row.pop("card")
            if card:
                row["decision"] = json.loads(card)
            label = row.pop("meta_label")
            provider_id = row.pop("meta_provider")
            if label:
                row["model"] = label
            if provider_id:
                row["provider"] = provider_id
            attachments = db.attachments_for(row["id"])
            if attachments:
                row["attachments"] = attachments
            feedback = db.db.execute(
                "SELECT rating,reason FROM response_feedback WHERE mid=?",
                (row["id"],),
            ).fetchone()
            if feedback:
                row["feedback"] = dict(feedback)
            if row["role"] == "assistant" and (used := experience.rule_sources(db, row["id"])):
                row["rule_sources"] = used
        return rows

    @app.get("/api/context/{sid}")
    async def context(sid: int):
        return db.context_info(sid)

    @app.get("/api/models")
    async def models():
        return db.profiles()

    def valid_base(value, key):
        url = value
        base = str(url).rstrip("/")
        if (
            url.scheme != "https"
            or url.username
            or url.password
            or url.query is not None
            or url.fragment is not None
            or db.clean(base) != base
            or (key and key in base)
        ):
            raise HTTPException(400, "请填写不含凭据、查询或片段的 HTTPS 接口地址")
        return base.removesuffix("/chat/completions").rstrip("/")

    @app.post("/api/models")
    async def save_model(m: Profile):
        if active or jobs.running or app.state.design_tasks or app.state.discovery.lock.locked():
            raise HTTPException(409, "请等待对话或生成任务结束")
        if not m.name.strip() or db.clean(m.name) != m.name:
            raise HTTPException(400, "模型名称格式不正确")
        if m.kind != "openai":
            if m.key not in (None, ""):
                raise HTTPException(400, "模型名或密钥格式不正确")
        elif m.key and (
            not re.fullmatch("[!-~]{10,512}", m.key) or m.key in m.model
        ):
            raise HTTPException(400, "模型名或密钥格式不正确")
        if db.clean(m.model) != m.model:
            raise HTTPException(400, "模型名或密钥格式不正确")
        existing = (
            db.db.execute(
                "SELECT base_url,secret FROM model_profiles WHERE id=?", (m.id,)
            ).fetchone()
            if m.id
            else None
        )
        if m.id and not existing:
            raise HTTPException(404, "模型配置不存在")
        base = "https://api.openai.com/v1"
        if m.kind == "openai":
            if m.base_url is not None:
                base = valid_base(m.base_url, m.key)
            elif existing:
                base = existing["base_url"]
            current = existing["base_url"] if existing else base
            if base != current and m.key is None and existing and existing["secret"]:
                raise HTTPException(
                    400, "切换地址需要重新输入密钥或勾选删除，旧密钥不会自动转发"
                )
        ident = db.configure_profile(
            m.name, m.kind, m.model, m.key, base if m.kind == "openai" else None, m.id
        )
        return dict(id=ident, profiles=db.profiles())

    @app.post("/api/models/{ident}/delete")
    async def drop_model(ident: int):
        if active or jobs.running or app.state.design_tasks or app.state.discovery.lock.locked():
            raise HTTPException(409, "请等待对话或生成任务结束")
        try:
            db.delete_profile(ident)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return db.profiles()

    @app.get("/api/model-capabilities")
    async def checked_capabilities():
        return capabilities.listing(db)

    @app.post("/api/probe")
    async def probe(p: Probe):
        if db.provider_kind(p.provider) in (None, "offline"):
            raise HTTPException(400, "模型配置不存在")
        if p.simulate:
            raise HTTPException(503, "模拟网络断开，未请求模型。关闭模拟后可重新测试")

        if p.revision and p.revision != model_roles.settings(db)["revision"]:
            raise HTTPException(409, "模型已变化，请刷新后测试")
        try:
            with capabilities.checking(db, p.provider, p.capability):
                await asyncio.wait_for(
                    capabilities.probe(db, p.provider, p.capability), 25
                )
        except asyncio.TimeoutError as exc:
            raise HTTPException(504, "网络超时，25 秒内未完成测试") from exc
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            detail = (
                str(exc)
                if type(exc) is ValueError
                else "模型响应格式异常，请检查兼容接口"
            )
            raise HTTPException(502, db.clean(detail)) from exc
        return {
            "message": {
                "chat": "连接成功，已收到模型正文",
                "tools": "工具调用格式正确，未执行工具",
                "schema": "结构化输出格式正确",
            }[p.capability]
        }

    @app.get("/api/audit")
    async def audit():
        return db.rows("SELECT * FROM audit ORDER BY id DESC LIMIT 100")

    @app.get("/api/state-machines")
    async def state_machines_snapshot():
        """只读状态目录和当前运行快照，供诊断工具与 Agent 检查上下文。"""
        return {
            "machines": state_machines.catalog(),
            "runtime": {
                "active_chats": [
                    run.state_snapshot()
                    for run in active.values()
                    if hasattr(run, "state_snapshot")
                ],
                "jobs_running": len(jobs.running),
                "news_checking": app.state.news_watch.lock.locked(),
                "discovery_running": bool(app.state.discovery.progress.get("running")),
            },
        }

    @app.get('/api/audit/{trace}')
    async def request_audit(trace: str):
        if not re.fullmatch('[0-9a-f]{12}', trace):
            raise HTTPException(400, '运行标识格式不正确')
        prefix = f'请求 {trace} · '
        rows = db.rows(
            'SELECT time,action,result FROM audit WHERE action GLOB ? ORDER BY id DESC LIMIT 100',
            prefix + '*',
        )
        # 旧审计的操作名和结果可能包含路径、工具参数或自定义模型名。
        events = []
        for row in reversed(rows):
            result = row['result'] or ''
            action = row['action'][len(prefix):]
            if action == '接口' and re.fullmatch(
                r'(?:/api/[\w/{.}:-]+|未知接口) · HTTP [45]\d\d · \d+ ms', result
            ):
                summary = result
            elif action == '路由':
                summary = '路由检查未通过'
            elif re.fullmatch(r'(已完成|部分完成|未完成|已取消|未获批准) · \d+ ms', result):
                summary = result
            elif result.startswith('失败 · '):
                summary = '执行失败'
            else:
                continue
            events.append(dict(time=row['time'], summary=summary))
        return events

    @app.post("/api/config")
    async def config(c: Config):
        if active or jobs.running or app.state.design_tasks or app.state.discovery.lock.locked():
            raise HTTPException(409, "请等待对话或生成任务结束")
        if (
            c.key
            and (
                c.provider != "openai"
                or not re.fullmatch("[!-~]{10,512}", c.key)
                or c.key in c.model
            )
        ) or db.clean(c.model) != c.model:
            raise HTTPException(400, "模型名或密钥格式不正确")
        base = None
        if c.base_url is not None:
            string = str(c.base_url).rstrip("/")
            base = valid_base(c.base_url, c.key) if c.provider == "openai" else None
            if c.provider != "openai":
                if (
                    c.base_url.scheme != "https"
                    or c.base_url.username
                    or c.base_url.password
                    or c.base_url.query is not None
                    or c.base_url.fragment is not None
                    or db.clean(string) != string
                    or (c.key and c.key in string)
                ):
                    raise HTTPException(
                        400, "请填写不含凭据、查询或片段的 HTTPS 接口地址"
                    )
            current = db.rows("SELECT base_url FROM config WHERE provider='openai'")[0][
                "base_url"
            ]
            if base != current and db.secret and c.key is None:
                raise HTTPException(
                    400, "切换地址需要重新输入密钥或勾选删除，旧密钥不会自动转发"
                )
        db.configure(c.provider, c.model, c.key, base)
        return db.settings()

    @app.get("/api/notes")
    async def archive():
        return db.notes(archive=True)

    @app.post("/api/note")
    async def note(n: Note):
        notes = db.notes(archive=True)
        if n.name not in notes or n.original != notes[n.name]:
            raise HTTPException(409, "记忆已变化，请重新打开")
        if db.clean(n.content) != n.content:
            raise HTTPException(400, "请移除敏感信息")
        from memory.revisions import replace_note
        replace_note(db, n.name, n.original, n.content)
        return True

    @app.post("/api/decision")
    async def decide(d: Decision):
        for run in active.values():
            future = run.pending.get(d.token)
            if future and not future.done():
                if d.offline:
                    if d.accept or d.unattended or getattr(run, "web_token", None) != d.token:
                        raise HTTPException(409, "仅可拒绝当前网页请求并离线继续")
                    run.offline_requested = True
                if d.accept and d.unattended:
                    from core import recovery
                    if not getattr(run, "recovery_spec", None):
                        raise HTTPException(409, "本次操作不支持自动恢复")
                    try:
                        recovery.enqueue(run)
                    except ValueError as exc:
                        decision_events.submitted(future, False)
                        future.set_result(False)
                        raise HTTPException(409, str(exc)) from exc
                decision_events.submitted(future, d.accept)
                future.set_result(d.accept)
                return True
        raise HTTPException(409, "确认已失效")

    @app.post("/api/chat")
    async def chat(c: Chat, request: Request):
        help_id = self_help.resolve(db, c)
        turn = intent.from_chat(c, db, help_id=help_id)
        sid = c.sid
        text = c.text.strip()
        routing = None
        main_role = c.provider == "main"
        if c.literal:
            if c.project or c.attachments or c.review or c.resume or c.continuation or c.provider=='offline':
                raise HTTPException(400,'按普通文本发送需要先选择聊天模型，不支持附带任务或文件')
            c.auto_route = False
            c.answer_only = True
        pending = (
            db.rows(
                "SELECT * FROM attachments WHERE id IN ("
                + ",".join("?" * len(c.attachments))
                + ") ORDER BY id",
                *c.attachments,
            )
            if c.attachments
            else []
        )
        if len(pending) != len(set(c.attachments)):
            raise HTTPException(400, "附件不存在或已删除")
        if any(row["sid"] not in (0, sid) for row in pending):
            raise HTTPException(400, "附件不可用")
        # 同名附件优先于工作区文件，显式绝对路径仍按服务器路径处理。
        upload_names = pending or (
            json_lines.recent(db, sid)
            if sid and re.search(r"\.(?:jsonl|ndjson)", text, re.I)
            else []
        )
        attachment_request = json_lines.refers_to(upload_names, text)
        # 新普通消息在选择模型前锁定路径。显式的项目、授权和写入指令保留原审批协议。
        path_check = None
        question = None
        selected_provider = c.provider
        help_card = None
        if help_id:
            help_card = self_help.answer(db, c, help_id)
            question = 'self_help'
            c.answer_only = True
            c.provider = 'offline'
            main_role = False
        if (
            c.unified
            and not turn.guarded and not c.answer_only
            and not (c.literal or c.project or c.resume or c.review or c.continuation)
            and not attachment_request
            and not text.startswith(
                ("/目录 ", "/授权目录 ", "/项目 ", "/写入 ", "/改进 ", "/执行 ", "/临时工具 ", "/运行技能 ")
            )
        ):
            try:
                items = list(paths.candidates(text))
                if file_access.knowledge(text, items):
                    question = "knowledge"
                elif not items and file_access.question(text):
                    question = "capability"
                elif not items and conversation.address_question(text):
                    question = "address"
                elif not items and file_access.parent_request(text):
                    question = "boundary"
                else:
                    path_check = local_files.parse(db, sid, text) or paths.read_intent(text)
                if question:
                    c.answer_only = True
                if path_check:
                    if c.attachments:
                        raise ValueError("检查路径时请先移除附件")
                    if isinstance(path_check, local_files.Request):
                        if path_check.op != "analyze" and not path_check.analysis:
                            c.provider = "offline"
                    else:
                        paths.scoped_path(db, sid, path_check[1])
                        c.provider = "offline"
            except ValueError as exc:
                db.audit(
                    sid or None,
                    "请求 " + request.state.trace + " · 路由",
                    db.clean(str(exc))[:160],
                )
                raise HTTPException(400, str(exc)) from exc
        # 独立查看记忆无需解析主力模型或检查自动路由配置。
        if text == "/记忆" and not (
            c.answer_only or c.project or c.resume or c.attachments or c.review or c.continuation
        ):
            c.provider = "offline"
            main_role = False
        if c.provider == "auto":
            routing = model_roles.settings(db)
            if not routing["routing"] or (
                c.routing_revision and c.routing_revision != routing["revision"]
            ):
                raise HTTPException(409, "智能路由未开启或配置已变化，请刷新后核对")
            c.provider = routing["main"]
        if c.provider == "main":
            c.provider = model_roles.selected(db, "main")
            if c.provider == "session":
                raise HTTPException(409, "请先指定主力模型或传入具体会话模型")
        if db.provider_kind(c.provider) is None:
            raise HTTPException(400, "模型配置不存在")
        comparison = None
        if text.startswith('/资料对照') and not c.literal:
            attribute = text.removeprefix('/资料对照 ').strip()
            if (len(c.attachments) != 3 or len(pending) != 3 or c.simulate or c.project
                    or c.resume or c.answer_only or c.review or c.continuation or path_check
                    or text != '/资料对照 ' + attribute or not 1 <= len(attribute) <= 100
                    or '\n' in attribute or db.clean(attribute) != attribute
                    or any(row['kind'] != 'text' or not row['text'].strip() or len(row['text']) > 2000 for row in pending)):
                raise HTTPException(400, '请仅附三份各不超过 2000 字的文本，并输入 /资料对照 属性名')
            if db.provider_kind(c.provider) == 'offline':
                raise HTTPException(400, '资料对照需要先选择可调用工具的模型，确认前不分享资料')
            comparison = (attribute, tuple(c.attachments))
        if sid and conversation.parent(db.db,sid)!=sid:
            raise HTTPException(409,"请打开所属对话")
        binding = conversation.binding(db.db,sid)
        routed = None
        if c.unified:
            if c.origin_sid or c.server_path:
                raise HTTPException(400,"不支持旧版会话交接参数")
            if c.auto_route and not turn.guarded and not (attachment_request or path_check or c.answer_only or c.project or c.resume or c.attachments or c.review or c.continuation):
                try:
                    c.project, routed = conversation.route(db, sid, text, turn=turn)
                    if c.project:
                        turn = intent.from_chat(c, db)
                except HTTPException as exc:
                    db.audit(sid or None,"请求 "+request.state.trace+" · 路由",db.clean(str(exc.detail))[:160])
                    raise
        elif sid and (binding["project"] if binding else "") != c.project:
            raise HTTPException(409, "切换项目请使用统一对话")
        if c.answer_only and not question and (c.project or c.continuation or c.resume or db.provider_kind(c.provider)=="offline" or (text.startswith("/") and not c.literal)):
            raise HTTPException(400,"仅普通模型问题可禁用本轮工具")
        selected_keys=c.evidence+c.receipts
        if selected_keys and (len(selected_keys)>4 or not c.project or any(not re.fullmatch("[0-9a-f]{64}", key) for key in selected_keys)):
            raise HTTPException(400, "仅项目对话可携带已选记忆")
        if c.origin_sid and (sid or not c.project or not db.rows("SELECT id FROM sessions WHERE id=? AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=sessions.id)",c.origin_sid)):
            raise HTTPException(409, "交接来源已变化")
        path_target = None
        if c.server_path and (sid or not c.project):
            raise HTTPException(409,"新路径需要独立项目会话")
        if c.project:
            project = pi_bridge.workspace.projects(db.root).get(c.project)
            try:
                if routed:
                    path_target=routed
                elif c.server_path:
                    path_target = paths.from_message(db,text,defer=True)
                    if not path_target or path_target.key != c.project:
                        raise ValueError("会话目标与本轮路径不符")
                elif not c.unified and binding and binding["path"]:
                    path_target = paths.PendingTarget(paths.permitted_path(binding["path"], db.root), bool(binding["single"]))
                    if path_target.key != c.project or path_target.single != bool(binding["single"]):
                        raise ValueError("服务器目标类型已变化，请重新指定路径")
                if path_target:
                    project=path_target.root
            except ValueError as exc:
                raise HTTPException(400,str(exc)) from exc
            if not project:
                raise HTTPException(400, "项目未授权或已移除，请检查 LINGER_PI_PROJECTS")
            if c.attachments or c.resume or c.simulate:
                raise HTTPException(400, "Pi 模式不支持附件、断点续写和模拟断网，请直接发送文本")
            try:
                pi_bridge.executable()
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        if c.review:
            if c.project or c.attachments or c.resume or c.answer_only or db.provider_kind(c.provider)=="offline":
                raise HTTPException(400,"计划仅可用于普通模型的本地执行")
            try:
                plan_review.validate(db,text,c.provider,c.review)
            except ValueError as exc:
                raise HTTPException(409,str(exc)) from exc
        if c.continuation:
            if c.project or c.attachments or c.resume or db.provider_kind(c.provider)=='offline':
                raise HTTPException(400,'请在原普通对话中使用模型接续，不支持附加文件')
            intent.validate_resume(db,c.continuation,sid,text)
        if c.resume and c.attachments:
            raise HTTPException(400, "续写时不能添加新附件")
        if not text and help_card:
            text = help_card["title"]
        if not text and not pending:
            raise HTTPException(400, "请输入内容或添加附件")
        if not text and pending:
            text = ""
        if db.clean(text) != text or any(
            db.clean(row["name"]) != row["name"] for row in pending
        ):
            raise HTTPException(400, "请输入内容并移除敏感信息")
        if c.resume and (not sid or db.provider_kind(c.provider) == "offline"):
            raise HTTPException(400, "请在原会话中选择模型后续写")
        if c.unified and not (c.project or c.answer_only or c.resume or path_check) and "提醒" in text:
            try:
                conversation.setting(text)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        if not sid:
            title = text[:28] or (pending[0]["name"][:28] if pending else "附件")
            sid = db.db.execute(
                "INSERT INTO sessions(title) VALUES(?)", (title,)
            ).lastrowid
        if not db.rows("SELECT id FROM sessions WHERE id=?", sid) or sid in active:
            raise HTTPException(409, "会话不存在或正在运行")
        visible_sid = sid
        if c.unified and binding:
            conversation.branch(db.db,sid,binding["project"],binding["path"],legacy=binding)
        if c.unified and c.project:
            binding=conversation.branch(db.db,visible_sid,c.project,path_target)
            sid=binding["sid"]
        if c.project:
            session = binding["session"] if binding else secrets.token_hex(16)
            if not binding:
                db.db.execute("INSERT INTO pi_sessions VALUES(?,?,?)", (sid, c.project, session))
                if path_target:
                    db.db.execute("INSERT INTO pi_paths VALUES(?,?,?)",(sid,str(path_target.path),bool(path_target.single)))
            run = pi_bridge.PiRun(db, sid, project, session)
            run.visible_sid = visible_sid
            run.path_target = path_target
            run.evidence = c.evidence
            run.receipts = c.receipts
            run.project_key = c.project
            run.origin_sid = c.origin_sid
        else:
            # 授权目录的本地指令存入项目分支，避免正文随普通聊天和记忆索引外发。
            root_sid=None
            if not turn.guarded and not attachment_request and not path_check and c.unified and c.auto_route and not c.attachments and (text.startswith(('/命令 ','/读取 ','/写入 ')) or re.fullmatch(r'(?:ls|pwd|date|find|grep)(?:\s+.*)?',text)):
                focus=conversation.current(db.db,sid)
                if focus and focus['path']:
                    root_sid,sid=sid,focus['sid']
            run = Run(db, sid, jobs)
            run.turn = turn
            run.ask_extra_memory = c.ask_extra_memory
            run.quick_reads = c.quick_reads if "quick_reads" in c.model_fields_set else None
            run.root_sid = root_sid
            run.main_role = main_role
            run.path_check = path_check
            run.question = question
            run.help_card = help_card
            run.selected_provider = selected_provider
            if routing and not (
                c.attachments
                or c.review
                or c.resume
                or c.continuation
                or c.answer_only
                or text.startswith("/")
            ):
                run.routing = routing
        run.reported_quick_reads = c.quick_reads if "quick_reads" in c.model_fields_set else None
        run.unified = c.unified and c.auto_route and not c.attachments
        run.reviewed_plan = c.review
        run.answer_only = c.answer_only
        run.literal = c.literal
        run.continuation = c.continuation
        run.simulate = c.simulate
        if c.resume:
            last = db.rows(
                "SELECT id,role,content FROM chat_history WHERE sid=? AND role IN ('user','assistant','partial') ORDER BY id DESC LIMIT 2",
                sid,
            )
            if (
                len(last) != 2
                or last[0]["role"] != "partial"
                or last[0]["id"] != c.resume
                or last[1]["role"] != "user"
                or len(last[0]["content"]) != c.length
            ):
                raise HTTPException(409, "断点已变化或已有新对话，请重新打开原会话")
            text = last[1]["content"]
            run.answer = db.clean(last[0]["content"])
            run.partial_id = c.resume
            run.resuming = True
            db.audit(sid, "断点续写", "用户发起")
        else:
            mid = db.add(sid, "help_question" if help_card else "path_question" if path_check else "user", text)
            run.goal_mid = mid
            run.comparison = comparison
            turn.compare(db, sid)
            if 'one_turn' in turn.restrictions and not c.project and not path_check:
                from memory import personal
                personal.exclude_command(db, sid, text)
            if not (path_check or question or c.project or c.attachments or c.simulate or run.root_sid or c.answer_only or c.review or c.continuation):
                from core import goal_chat, mail_draft
                if db.provider_kind(c.provider) == 'offline':
                    run.goal_reply = mail_draft.handle(db, sid, mid, db.clean(text))
                # 指名的提醒始终交给日程。只有没有指定对象的改期才可能属于当前目标。
                move = turn.setting and turn.setting[0] == 'move' and not turn.setting[1]['id']
                if not getattr(run, 'goal_reply', None) and (not turn.guarded or turn.task in ('reference', 'draft')) and (not turn.setting or move):
                    run.goal_reply = goal_chat.handle(db, sid, mid, db.clean(text))
                if getattr(run, "goal_reply", None):
                    jobs.stop_revoked_goals()
            if not getattr(run, "goal_reply", None) and not turn.guarded and not turn.setting and 'one_turn' not in turn.restrictions and not path_check and run.unified and not c.project and not c.simulate and not run.root_sid and not c.answer_only and not text.startswith("/") and db.provider_kind(c.provider)!="offline":
                from memory import candidates
                if not agent_memory_request(text) and not conversation.setting(text):
                    candidates.enqueue(db,mid,sid,text)
            for row in pending:
                db.db.execute("UPDATE attachments SET sid=? WHERE id=?", (sid, row["id"]))
                db.db.execute(
                    "INSERT OR IGNORE INTO message_attachments VALUES(?,?)",
                    (mid, row["id"]),
                )
        run.trace_id=request.state.trace
        active[visible_sid] = run

        async def stream():
            presence.update(run, "warming")
            outcome = "idle"
            task = asyncio.create_task(run.start(c.provider, text))
            try:
                yield dump(dict(kind="sid", value=visible_sid)) + "\n"
                while (event := await run.queue.get()) is not None:
                    presence.chat(run, event, event.pop("_tool", run.tool_name))
                    if event["kind"] == "notice":
                        outcome = "declined"
                    if event["kind"] == "error":
                        outcome = "error"
                    yield dump(event) + "\n"
                if outcome == "declined":
                    outcome = "idle"
                elif outcome != "error":
                    outcome = "done"
            finally:
                presence.update(run, outcome)
                if outcome == "done" and not help_card and not c.project and not text.startswith("/"):
                    app.state.turn_finished.set()
                task.cancel()
                if task.done():
                    active.pop(visible_sid, None)
                else:
                    task.add_done_callback(lambda _: active.pop(visible_sid, None))

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    IMAGE_EXT = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
    VIDEO_EXT = {"mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm"}
    TEXT_EXT = {"txt", "md", "csv", "tsv", "json", "log", "yaml", "yml"} | json_lines.EXTENSIONS

    def sniff(ext, data):
        if ext == "png":
            return data.startswith(b"\x89PNG\r\n\x1a\n")
        if ext in ("jpg", "jpeg"):
            return data.startswith(b"\xff\xd8\xff")
        if ext == "gif":
            return data.startswith((b"GIF87a", b"GIF89a"))
        if ext == "webp":
            return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        if ext in ("mp4", "mov"):
            return data[4:8] == b"ftyp"
        if ext == "webm":
            return data.startswith(b"\x1a\x45\xdf\xa3")
        return True

    @app.post("/api/attachments")
    async def upload(file: UploadFile = File(...), sid: int = Form(0)):
        if sid and not db.rows("SELECT id FROM sessions WHERE id=?", sid):
            raise HTTPException(404, "会话不存在")
        raw = await file.read(20 * 1024 * 1024 + 1)
        name = re.sub(r"[\x00-\x1f\x7f]", "", Path(file.filename or "").name).strip()
        name = db.clean(name)[:120] or "附件"
        ext = name.rsplit(".", 1)[1].lower() if "." in name else ""
        if ext in IMAGE_EXT:
            kind, mime, limit = "image", IMAGE_EXT[ext], 10 * 1024 * 1024
        elif ext in VIDEO_EXT:
            kind, mime, limit = "video", VIDEO_EXT[ext], 20 * 1024 * 1024
        elif ext in TEXT_EXT:
            kind, mime, limit = "text", "text/plain", 10 * 1024 * 1024
        else:
            kind, mime, limit = "file", "application/octet-stream", 10 * 1024 * 1024
        if len(raw) > limit:
            raise HTTPException(413, "附件过大，图片和文本不超过 10 MiB，视频不超过 20 MiB")
        if kind in ("image", "video") and not sniff(ext, raw):
            raise HTTPException(400, "附件内容与扩展名不匹配")
        body = ""
        if kind == "text":
            if b"\x00" in raw:
                raise HTTPException(400, "文本附件包含不可读内容")
            try:
                body = raw.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise HTTPException(400, "文本附件需为 UTF-8 编码") from exc
        stored = secrets.token_hex(16) + ("." + ext if kind in ("image", "video") else ".bin")
        path = db.attachment_path(stored)
        path.write_bytes(raw)
        path.chmod(0o600)
        ident = db.db.execute(
            "INSERT INTO attachments(sid,name,mime,size,kind,text,stored,created) VALUES(?,?,?,?,?,?,?,?)",
            (sid, name, mime, len(raw), kind, body[:20000], stored, db_time()),
        ).lastrowid
        db.audit(sid or None, "上传附件", name)
        return dict(
            id=ident,
            name=name,
            mime=mime,
            size=len(raw),
            kind=kind,
        )

    @app.get("/api/attachments/{ident}/preview")
    async def preview_jsonl(ident: int, sid: int):
        row = db.db.execute(
            "SELECT name,stored,size FROM attachments WHERE id=? AND sid=?", (ident, sid)
        ).fetchone()
        if not row or not json_lines.supported(row["name"]):
            raise HTTPException(404, "当前会话中没有此 JSONL 附件")
        try:
            content = await asyncio.to_thread(json_lines.preview, db, row, 8000)
            return {"content": db.clean(content)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/attachments/{ident}")
    async def attachment(ident: int):
        row = db.db.execute("SELECT * FROM attachments WHERE id=?", (ident,)).fetchone()
        if not row:
            raise HTTPException(404, "附件不存在")
        path = db.attachment_path(row["stored"])
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, "附件不存在")
        inline = row["kind"] in ("image", "video")
        return FileResponse(
            path,
            media_type=row["mime"],
            filename=row["name"],
            content_disposition_type="inline" if inline else "attachment",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.post("/api/attachments/{ident}/delete")
    async def drop_attachment(ident: int):
        row = db.db.execute("SELECT * FROM attachments WHERE id=?", (ident,)).fetchone()
        if not row:
            raise HTTPException(404, "附件不存在")
        if db.db.execute("SELECT 1 FROM message_attachments WHERE aid=?", (ident,)).fetchone():
            raise HTTPException(409, "附件已发送，不能删除")
        db.db.execute("DELETE FROM attachments WHERE id=?", (ident,))
        path = db.attachment_path(row["stored"])
        if path.is_file() and not path.is_symlink():
            path.unlink()
        return True

    @app.post("/api/feedback")
    async def feedback(r: Rating):
        row = db.db.execute(
            "SELECT sid,role,content FROM messages WHERE id=?", (r.mid,)
        ).fetchone()
        if not row or row["role"] not in ("assistant", "partial"):
            raise HTTPException(404, "回答不存在")
        if db.clean(r.reason) != r.reason:
            raise HTTPException(400, "请移除敏感内容")
        if r.rating == 0:
            db.db.execute("DELETE FROM response_feedback WHERE mid=?", (r.mid,))
        else:
            db.db.execute(
                "INSERT OR REPLACE INTO response_feedback(mid,sid,rating,reason,created) VALUES(?,?,?,?,?)",
                (r.mid, row["sid"], r.rating, r.reason, db_time()),
            )
        experience.invalidate(db)
        try:
            db.save_user_feedback(r.mid, row["sid"], r.rating, r.reason, row["content"])
        except (OSError, ValueError) as exc:
            raise HTTPException(500, "偏好记忆写入失败，请检查记忆文件权限") from exc
        db.audit(row["sid"], "回答反馈", "已有帮助" if r.rating == 1 else "没有帮助" if r.rating == -1 else "已取消")
        return dict(mid=r.mid, rating=r.rating, reason=r.reason)

    app.mount("/", StaticFiles(directory=BASE / "web", html=True))
    return app
