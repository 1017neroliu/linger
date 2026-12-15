import asyncio
import os
import re
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl

import identity
import live
import stage3
import stage4
import studio
from agent import Run, dump
from jobs import Jobs
from presence import Presence
from stage2 import lifecycle, routes
from storage import Store, atomic

BASE = Path(__file__).parent


class Config(BaseModel):
    provider: Literal["openai", "ollama"]
    model: str = Field(pattern=r"^[\w.:/-]{1,100}$")
    base_url: HttpUrl | None = None
    key: str | None = Field(None, max_length=512)


class Chat(BaseModel):
    provider: Literal["offline", "openai", "ollama"]
    text: str = Field(min_length=1, max_length=8000)
    sid: int = 0
    resume: int = Field(0, ge=0)
    length: int = Field(0, ge=0)


class Note(BaseModel):
    name: str
    content: str = Field(max_length=12000)
    original: str


class Decision(BaseModel):
    token: str
    accept: bool


def create_app(root=None):
    db = Store(root or os.getenv("LINGER_DATA", BASE / "data"))
    jobs = Jobs(db)
    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifecycle(jobs)
    )
    presence = jobs.presence = Presence(app)
    routes(app, jobs)
    stage3.routes(app, jobs)
    active = {}
    stage4.routes(app, jobs, active)
    identity.routes(app, jobs, active)
    live.routes(app, db)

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
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        return response

    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return Response("输入格式不正确", status_code=422)

    @app.get("/api/home")
    async def home():
        return dict(
            sessions=db.rows("SELECT * FROM sessions ORDER BY id DESC"),
            settings=db.settings(),
            notes=db.notes(),
            latest=db.db.execute(
                "SELECT coalesce(max(id),0) FROM messages WHERE role='delivery'"
            ).fetchone()[0],
        )

    @app.get("/api/history/{sid}")
    async def history(sid: int):
        return db.rows(
            "SELECT id,role,content FROM messages WHERE sid=? ORDER BY id", sid
        )

    @app.get("/api/audit")
    async def audit():
        return db.rows("SELECT * FROM audit ORDER BY id DESC LIMIT 100")

    @app.post("/api/config")
    async def config(c: Config):
        if active or jobs.running:
            raise HTTPException(409, "请等待对话结束")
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
            url = c.base_url
            base = str(url).rstrip("/")
            if (
                c.provider != "openai"
                or url.scheme != "https"
                or url.username
                or url.password
                or url.query is not None
                or url.fragment is not None
                or db.clean(base) != base
                or (c.key and c.key in base)
            ):
                raise HTTPException(400, "请填写不含凭据、查询或片段的 HTTPS 接口地址")
            base = base.removesuffix("/chat/completions").rstrip("/")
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
        if n.name == "MEMORY.md":
            studio.retire(db, notes[n.name], n.content)
        db.exclude_replaced(notes[n.name], n.content)
        atomic(db.memory / n.name, n.content)
        db.audit(None, n.name, "手动编辑")
        return True

    @app.post("/api/decision")
    async def decide(d: Decision):
        for run in active.values():
            future = run.pending.get(d.token)
            if future and not future.done():
                future.set_result(d.accept)
                return True
        raise HTTPException(409, "确认已失效")

    @app.post("/api/chat")
    async def chat(c: Chat):
        sid = c.sid
        text = c.text.strip()
        if not text or db.clean(text) != text:
            raise HTTPException(400, "请输入内容并移除敏感信息")
        if c.resume and (not sid or c.provider == "offline"):
            raise HTTPException(400, "请在原会话中选择模型后续写")
        if not sid:
            sid = db.db.execute(
                "INSERT INTO sessions(title) VALUES(?)", (text[:28],)
            ).lastrowid
        if not db.rows("SELECT id FROM sessions WHERE id=?", sid) or sid in active:
            raise HTTPException(409, "会话不存在或正在运行")
        run = Run(db, sid, jobs)
        if c.resume:
            last = db.rows(
                "SELECT id,role,content FROM messages WHERE sid=? AND role IN ('user','assistant','partial') ORDER BY id DESC LIMIT 2",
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
            db.add(sid, "user", text)
        active[sid] = run

        async def stream():
            presence.update(run, "warming")
            outcome = "idle"
            task = asyncio.create_task(run.start(c.provider, text))
            try:
                yield dump(dict(kind="sid", value=sid)) + "\n"
                while (event := await run.queue.get()) is not None:
                    presence.chat(run, event, run.tool_name)
                    if event["kind"] == "error":
                        outcome = "error"
                    yield dump(event) + "\n"
                if outcome != "error":
                    outcome = "done"
            finally:
                presence.update(run, outcome)
                task.cancel()
                if task.done():
                    active.pop(sid, None)
                else:
                    task.add_done_callback(lambda _: active.pop(sid, None))

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    app.mount("/", StaticFiles(directory=BASE / "web", html=True))
    return app
