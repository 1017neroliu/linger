"""手动同步私聊，模型仅拟稿。每次外发需确认固定内容和目标。"""

import asyncio
import re
import secrets
import time
from contextlib import contextmanager
from fastapi import HTTPException
from pydantic import BaseModel, Field
import agent
import continuity
import integrations as remote
import maintenance
import skills
from integrations import Channel


class Bot(BaseModel):
    token: str = Field(max_length=256)


class Draft(BaseModel):
    provider: str = Field(
        pattern=r"^(?:offline|openai|ollama|profile:[1-9]\d*)$"
    )


class Reply(BaseModel):
    body: str = Field(min_length=1, max_length=3500)


class Decision(BaseModel):
    token: str
    accept: bool


async def bot(channel, token, method, /, **params):
    if channel == "telegram":
        return await remote.request(
            f"https://api.telegram.org/bot{token}/{method}", json=params
        )
    return await remote.request(
        "https://slack.com/api/" + method,
        headers={"Authorization": "Bearer " + token},
        data=params,
    )


async def fetch(channel, token, position):
    events = []
    if channel == "telegram":
        updates = await bot(
            channel,
            token,
            "getUpdates",
            offset=int(position or 0),
            allowed_updates=["message"],
            timeout=0,
        )
        for row in updates["result"]:
            position = str(row["update_id"] + 1)
            msg = row.get("message", {})
            sender = msg.get("from", {})
            room = msg.get("chat", {})
            if (
                room.get("type") == "private"
                and not sender.get("is_bot")
                and sender.get("id")
                and sender["id"] == room.get("id")
                and msg.get("text")
            ):
                peer = str(sender["id"])
                events.append((str(row["update_id"]), peer, peer, msg["text"]))
    else:
        latest = position
        rooms = await bot(channel, token, "conversations.list", types="im", limit=10)
        for room in rooms["channels"]:
            if not room.get("is_im") or not room.get("user"):
                continue
            history = await bot(
                channel, token, "conversations.history", channel=room["id"], limit=15
            )
            for msg in reversed(history["messages"]):
                if msg["ts"] <= position:
                    continue
                latest = max(latest, msg["ts"])
                if (
                    msg.get("user") == room["user"]
                    and msg.get("text")
                    and not msg.get("subtype")
                    and not msg.get("bot_id")
                ):
                    events.append(
                        (
                            room["id"] + ":" + msg["ts"],
                            room["user"],
                            room["id"],
                            msg["text"],
                        )
                    )
        position = latest
    return events, position


def routes(app, jobs, active):
    store = jobs.store
    db = store.db
    codes = {}
    pending = {}
    busy = set()
    skills.routes(app, store)

    @contextmanager
    def transaction():
        db.execute("BEGIN")
        try:
            yield
            db.commit()
        except Exception:
            db.rollback()
            raise

    def prepare(channel, version, payload, ident=None):
        if any(store.clean(v) != v or not v.strip() for v in payload.values()):
            raise HTTPException(400, "请检查内容并移除敏感信息")
        for key in list(pending):
            if pending[key][0] < time.monotonic():
                pending.pop(key)
        token = secrets.token_urlsafe()
        pending[token] = (time.monotonic() + 60, channel, version, payload, ident)
        store.audit(None, channel, "等待发送确认")
        return dict(token=token, channel=channel, **payload)

    remote.routes(app, store, prepare)

    @app.get("/api/extensions")
    async def state():
        services = [r["name"] for r in store.rows("SELECT name FROM integrations")]
        return dict(
            skills=store.rows("SELECT s.*,coalesce(m.maintainer,'本人') maintainer,m.verified_revision FROM skills s LEFT JOIN skill_metadata m USING(name) ORDER BY s.name"),
            services=services,
            scopes=(
                remote.get(store, "google")["scopes"] if "google" in services else []
            ),
            peers=store.rows("SELECT * FROM peers"),
            inbox=store.rows("SELECT * FROM inbox ORDER BY id DESC LIMIT 50"),
        )

    @app.get("/api/security")
    async def audit():
        issues = await asyncio.to_thread(maintenance.inspect, store.root)
        summary = await asyncio.to_thread(maintenance.pi_check, store.root)
        return [summary, *(issues or ["未发现已知风险"])]

    @app.post("/api/channels/{channel}/config")
    async def configure(channel: Channel, b: Bot):
        if channel in busy:
            raise HTTPException(409, "渠道正在使用")
        if b.token and not re.fullmatch(
            r"\d+:[\w-]{20,}" if channel == "telegram" else r"xoxb-[\w-]{10,}", b.token
        ):
            raise HTTPException(400, "请填写正确的机器人令牌")
        codes.pop(channel, None)
        with transaction():
            db.execute("DELETE FROM peers WHERE channel=?", (channel,))
            db.execute("DELETE FROM cursors WHERE channel=?", (channel,))
            db.execute("DELETE FROM integrations WHERE name=?", (channel,))
            db.execute(
                "UPDATE inbox SET status='已断开' WHERE channel=? AND status NOT IN ('已发送','结果未知')",
                (channel,),
            )
            if b.token:
                remote.put(
                    store, channel, dict(token=b.token, version=secrets.token_hex(16))
                )
            store.audit(None, channel, "已配置，需重新配对" if b.token else "已断开")
        return True

    @app.post("/api/channels/{channel}/pair")
    async def pair(channel: Channel):
        remote.get(store, channel)
        if store.rows("SELECT 1 FROM peers WHERE channel=?", channel):
            raise HTTPException(409, "请先断开旧设备")
        code = secrets.token_hex(10)
        codes[channel] = (time.monotonic() + 300, code)
        return "linger-pair " + code

    @app.post("/api/channels/{channel}/sync")
    async def sync(channel: Channel):
        if channel in busy:
            raise HTTPException(409, "正在同步")
        busy.add(channel)
        try:
            auth = remote.get(store, channel)
            cursor = db.execute(
                "SELECT position FROM cursors WHERE channel=?", (channel,)
            ).fetchone()
            events, pos = await fetch(
                channel, auth["token"], cursor[0] if cursor else ""
            )
            count = blocked = 0
            for event, peer, room, text in events:
                if text.startswith("linger-pair"):
                    until, code = codes.get(channel, (0, ""))
                    if until > time.monotonic() and secrets.compare_digest(
                        text.strip().encode(), ("linger-pair " + code).encode()
                    ):
                        codes.pop(channel)
                        row = db.execute("SELECT sid FROM peers LIMIT 1").fetchone()
                        sid = (
                            row[0]
                            if row
                            else db.execute(
                                "INSERT INTO sessions(title) VALUES('跨渠道私聊')"
                            ).lastrowid
                        )
                        db.execute(
                            "INSERT INTO peers VALUES(?,?,?,?)",
                            (channel, peer, room, sid),
                        )
                        store.audit(sid, channel, "私聊已配对")
                    continue
                if not store.rows(
                    "SELECT 1 FROM peers WHERE channel=? AND peer=? AND room=?",
                    channel,
                    peer,
                    room,
                ):
                    blocked += 1
                    continue
                if len(text) > 8000 or not text.strip():
                    continue
                count += db.execute(
                    "INSERT OR IGNORE INTO inbox(channel,event,peer,text) VALUES(?,?,?,?)",
                    (channel, event, peer, store.clean(text)),
                ).rowcount
            db.execute("INSERT OR REPLACE INTO cursors VALUES(?,?)", (channel, pos))
            result = f"新增 {count} 条，拦截未配对消息 {blocked} 条"
            store.audit(None, channel, result)
            return result
        finally:
            busy.discard(channel)

    def item(ident):
        row = db.execute(
            "SELECT i.*,p.sid,p.room FROM inbox i JOIN peers p USING(channel,peer) WHERE id=?",
            (ident,),
        ).fetchone()
        if not row or row["status"] not in ("待处理", "已拟稿"):
            raise HTTPException(409, "消息已处理或配对已失效")
        return row

    @app.post("/api/inbox/{ident}/draft")
    async def draft(ident: int, d: Draft):
        row = item(ident)
        sid = row["sid"]
        channel = row["channel"]
        if row["status"] != "待处理" or sid in active or channel in busy:
            raise HTTPException(409, "会话正忙或已拟稿")
        run = agent.Run(store, sid)
        active[sid] = run
        busy.add(channel)
        run.readonly = True
        jobs.presence.update(run, "thinking")
        try:
            await continuity.until_stalled(
                run.loop(d.provider, row["text"]),
                agent.MODEL_TIMEOUT,
                lambda: run.progress_at,
            )
            reply = store.clean(run.answer)
            if not reply:
                raise ValueError()
            with transaction():
                store.add(sid, "user", row["text"])
                store.add(sid, "assistant", reply)
                db.execute(
                    "UPDATE inbox SET reply=?,status='已拟稿' WHERE id=?",
                    (reply, ident),
                )
                store.audit(sid, channel, "拟稿完成")
            return True
        except asyncio.TimeoutError:
            raise HTTPException(
                408, f"拟稿达到 {agent.MODEL_TIMEOUT} 秒时限，未发送"
            ) from None
        except Exception:
            raise HTTPException(
                400, "拟稿失败，请检查模型、预算或离线指令。私聊不支持工具。"
            ) from None
        finally:
            jobs.presence.update(run, "idle")
            active.pop(sid, None)
            busy.discard(channel)

    @app.post("/api/inbox/{ident}/prepare")
    async def reply(ident: int, r: Reply):
        row = item(ident)
        channel = row["channel"]
        if channel in busy or row["status"] != "已拟稿":
            raise HTTPException(409, "请先完成拟稿")
        return prepare(
            channel,
            remote.get(store, channel)["version"],
            dict(to=row["peer"], room=row["room"], body=r.body),
            ident,
        )

    @app.post("/api/outbound")
    async def send(d: Decision):
        entry = pending.pop(d.token, None)
        if not entry or entry[0] < time.monotonic():
            raise HTTPException(409, "确认已失效，请重新预览")
        _, channel, version, payload, ident = entry
        if not d.accept:
            store.audit(None, channel, "拒绝发送")
            return False
        auth = remote.get(store, channel)
        if version != auth["version"] or channel in busy:
            raise HTTPException(409, "连接已变化或正忙，请重新预览")
        if ident:
            row = item(ident)
            if row["room"] != payload["room"] or row["status"] != "已拟稿":
                raise HTTPException(409, "目标已变化")
            db.execute("UPDATE inbox SET status='结果未知' WHERE id=?", (ident,))
        store.audit(None, channel, "用户确认发送")
        busy.add(channel)
        try:
            if channel == "google":
                await remote.mail(store, payload)
            elif channel == "telegram":
                await bot(
                    channel,
                    auth["token"],
                    "sendMessage",
                    chat_id=payload["room"],
                    text=payload["body"],
                    link_preview_options={"is_disabled": True},
                )
            else:
                await bot(
                    channel,
                    auth["token"],
                    "chat.postMessage",
                    channel=payload["room"],
                    text=payload["body"],
                    mrkdwn="false",
                    unfurl_links="false",
                    unfurl_media="false",
                )
            if ident:
                db.execute(
                    "UPDATE inbox SET status='已发送',reply=? WHERE id=?",
                    (payload["body"], ident),
                )
            store.audit(None, channel, "已发送")
            return True
        except Exception:
            store.audit(None, channel, "发送未确认，请核对远端")
            raise
        finally:
            busy.discard(channel)
