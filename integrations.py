"""固定服务地址，授权信息只在本机加密存放。"""

import base64
import hashlib
import json
import re
import secrets
import time
from email.message import EmailMessage
from urllib.parse import urlencode
import httpx
from fastapi import HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from typing import Literal

GOOGLE = "https://www.googleapis.com/auth/"
SCOPES = {
    "gmail": "gmail.readonly",
    "calendar": "calendar.events.readonly",
    "drive": "drive.metadata.readonly",
    "send": "gmail.send",
}
TOKEN = "https://oauth2.googleapis.com/token"
Channel = Literal["telegram", "slack"]


class Google(BaseModel):
    client: str = Field(pattern=r"^[\w-]+\.apps\.googleusercontent\.com$")
    secret: str = Field(min_length=6, max_length=256)
    scopes: list[Literal["gmail", "send", "calendar", "drive"]] = Field(
        min_length=1, max_length=4
    )


class Search(BaseModel):
    service: Literal["gmail", "calendar", "drive"]
    query: str = Field(min_length=1, max_length=160)


class Mail(BaseModel):
    to: str = Field(pattern=r"^[\w.+-]+@[A-Za-z0-9.-]+\.[a-zA-Z]{2,}$", max_length=200)
    subject: str = Field(min_length=1, max_length=180, pattern=r"^[^\r\n]+$")
    body: str = Field(min_length=1, max_length=12000)


def put(store, name, value):
    encrypted = store.cipher.encrypt(json.dumps(value).encode()).decode()
    store.db.execute(
        "INSERT OR REPLACE INTO integrations VALUES(?,?)", (name, encrypted)
    )


def get(store, name):
    row = store.db.execute(
        "SELECT value FROM integrations WHERE name=?", (name,)
    ).fetchone()
    if not row:
        raise HTTPException(409, "请先连接服务")
    return json.loads(store.cipher.decrypt(row[0]))


async def request(url, **kwargs):
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await (
                client.post(url, **kwargs)
                if "data" in kwargs or "json" in kwargs
                else client.get(url, **kwargs)
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or data.get("ok") is False:
                raise ValueError()
            return data
    except Exception:
        raise HTTPException(
            502,
            "服务请求失败，请检查网络、权限或限流。发送结果未知时请先核对远端记录。",
        ) from None


async def google(store, scope, url, **kwargs):
    auth = get(store, "google")
    if scope not in auth["scopes"]:
        raise HTTPException(403, "需要重新授权对应权限")
    if auth["expires"] <= time.time() + 60:
        result = await request(
            TOKEN,
            data=dict(
                client_id=auth["client"],
                client_secret=auth["secret"],
                refresh_token=auth["refresh"],
                grant_type="refresh_token",
            ),
        )
        if not result.get("access_token") or auth != get(store, "google"):
            raise HTTPException(409, "授权已变化，请重新授权")
        auth.update(
            access=result["access_token"],
            expires=time.time() + result.get("expires_in", 3600),
        )
        put(store, "google", auth)
    return await request(
        url, headers={"Authorization": "Bearer " + auth["access"]}, **kwargs
    )


async def search(store, s):
    if s.service == "gmail":
        base = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
        data = await google(store, "gmail", base, params=dict(q=s.query, maxResults=5))
        items = []
        for m in data.get("messages", []):
            if not re.fullmatch("[a-zA-Z0-9_-]+", m["id"]):
                continue
            msg = await google(
                store,
                "gmail",
                base + "/" + m["id"],
                params={
                    "format": "metadata",
                    "metadataHeaders": ["Subject", "From", "Date"],
                },
            )
            items.append(
                " · ".join(
                    h.get("value", "")
                    for h in msg.get("payload", {}).get("headers", [])
                    if h["name"].lower() in ("subject", "from", "date")
                )
            )
    elif s.service == "calendar":
        data = await google(
            store,
            "calendar",
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            params=dict(
                q=s.query, maxResults=10, singleEvents="true", orderBy="startTime"
            ),
        )
        items = [
            str(x["start"].get("dateTime") or x["start"].get("date"))
            + " · "
            + x.get("summary", "无标题")
            for x in data.get("items", [])
        ]
    else:
        term = s.query.replace("\\", "\\\\").replace("'", "\\'")
        data = await google(
            store,
            "drive",
            "https://www.googleapis.com/drive/v3/files",
            params=dict(
                q=f"trashed=false and name contains '{term}'",
                pageSize=10,
                fields="files(name,modifiedTime)",
            ),
        )
        items = [
            x["name"] + " · " + x.get("modifiedTime", "") for x in data.get("files", [])
        ]
    return [store.clean(x[:500]) for x in items]


async def mail(store, payload):
    msg = EmailMessage()
    msg["To"] = payload["to"]
    msg["Subject"] = payload["subject"]
    msg.set_content(payload["body"])
    await google(
        store,
        "send",
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        json={"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()},
    )


def routes(app, store, prepare):
    pending = {}

    @app.post("/api/google/start")
    async def start(g: Google, req: Request):
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        redirect = str(req.base_url) + "oauth/google"
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        pending.clear()
        pending[state] = (time.monotonic() + 300, g, redirect, verifier)
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
            dict(
                client_id=g.client,
                redirect_uri=redirect,
                response_type="code",
                scope=" ".join(GOOGLE + SCOPES[k] for k in g.scopes),
                state=state,
                code_challenge=challenge,
                code_challenge_method="S256",
                access_type="offline",
                prompt="consent",
            )
        )

    @app.get("/oauth/google", response_class=PlainTextResponse)
    async def callback(req: Request):
        state = req.query_params.get("state")
        record = pending.get(state)
        code = req.query_params.get("code")
        if (
            not record
            or record[0] < time.monotonic()
            or not code
            or record[2] != str(req.base_url) + "oauth/google"
        ):
            raise HTTPException(400, "授权无效或超时，请重新开始")
        _, g, redirect, verifier = record
        pending[state] = None
        info = await request(
            TOKEN,
            data=dict(
                client_id=g.client,
                client_secret=g.secret,
                redirect_uri=redirect,
                grant_type="authorization_code",
                code=code,
                code_verifier=verifier,
            ),
        )
        if (
            state not in pending
            or not info.get("refresh_token")
            or not info.get("access_token")
            or set(info.get("scope", "").split())
            != {GOOGLE + SCOPES[k] for k in g.scopes}
        ):
            raise HTTPException(400, "授权权限不匹配或缺少离线授权，请重新连接")
        pending.clear()
        put(
            store,
            "google",
            dict(
                **g.model_dump(),
                access=info["access_token"],
                refresh=info["refresh_token"],
                expires=time.time() + info.get("expires_in", 3600),
                version=secrets.token_hex(16),
            ),
        )
        store.audit(None, "Google", "授权成功")
        return "授权成功，请关闭此页，回到灵儿刷新连接状态。"

    @app.post("/api/google/disconnect")
    async def disconnect():
        pending.clear()
        store.db.execute("DELETE FROM integrations WHERE name='google'")
        store.audit(None, "Google", "本机授权已清除")
        return True

    @app.post("/api/google/search")
    async def lookup(s: Search):
        if store.clean(s.query) != s.query:
            raise HTTPException(400, "请移除敏感信息")
        store.audit(None, s.service, "用户确认检索")
        return await search(store, s)

    @app.post("/api/google/prepare")
    async def compose(m: Mail):
        auth = get(store, "google")
        if "send" not in auth["scopes"]:
            raise HTTPException(403, "缺少发信权限")
        return prepare("google", auth["version"], m.model_dump())
