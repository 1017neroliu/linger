import asyncio
import json

import httpx

import agent
import budget
from app import create_app
from storage import Store


KEY = "test-key-1234567890"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


async def client(root):
    app = create_app(root)
    c = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    )
    c.headers["x-linger"] = "1"
    return c


def test_profiles_crud_validation_and_budget(tmp_path):
    async def check():
        store = Store(tmp_path)
        store.db.close()
        async with await client(tmp_path) as c:
            r = await c.post(
                "/api/models",
                json={
                    "name": "备用网关",
                    "kind": "openai",
                    "model": "gpt-x",
                    "base_url": "https://gateway.example/v1/chat/completions",
                    "key": KEY,
                },
            )
            assert r.status_code == 200, r.text
            ident = r.json()["id"]
            rows = (await c.get("/api/models")).json()
            assert len(rows) == 1 and rows[0]["has_key"]
            assert rows[0]["base_url"] == "https://gateway.example/v1"
            assert KEY not in r.text and rows[0]["fingerprint"]
            home = (await c.get("/api/home")).json()
            assert home["profiles"][0]["name"] == "备用网关"
            # 切换地址必须重填密钥
            bad = await c.post(
                "/api/models",
                json={
                    "id": ident,
                    "name": "备用网关",
                    "kind": "openai",
                    "model": "gpt-x",
                    "base_url": "https://other.example/v1",
                    "key": None,
                },
            )
            assert bad.status_code == 400
            ok = await c.post(
                "/api/models",
                json={
                    "id": ident,
                    "name": "备用网关",
                    "kind": "openai",
                    "model": "gpt-y",
                    "base_url": "https://other.example/v1",
                    "key": KEY,
                },
            )
            assert ok.status_code == 200
            # ollama 不接受非空密钥
            denied = await c.post(
                "/api/models",
                json={
                    "name": "本机",
                    "kind": "ollama",
                    "model": "qwen",
                    "key": KEY,
                },
            )
            assert denied.status_code == 400
            local = await c.post(
                "/api/models",
                json={"name": "本机", "kind": "ollama", "model": "qwen", "key": ""},
            )
            assert local.status_code == 200
            assert (await c.post("/api/models", json={
                "name": "x", "kind": "openai", "model": "m",
                "base_url": "http://plain.example/v1", "key": KEY,
            })).status_code in (400, 422)
            # 离线探测与对话校验
            assert (await c.post("/api/probe", json={"provider": "profile:99"})).status_code == 400
        store = Store(tmp_path)
        assert store.provider_kind(f"profile:{ident}") == "openai"
        cfg = store.model_config(f"profile:{ident}")
        assert cfg["base_url"] == "https://other.example/v1" and cfg["secret"] == KEY
        assert KEY not in repr(store.profiles())
        assert KEY not in store.clean(f"密钥 {KEY}")
        store.rows("UPDATE limits_config SET rate=2 WHERE id=1")
        r1 = budget.Reservation(store, f"profile:{ident}", {"messages": [], "max_tokens": 10, "model": "gpt-y"})
        assert r1.rate == 2 / 1_000_000
        r2 = budget.Reservation(store, "ollama", {"messages": [], "max_tokens": 10, "model": "gpt-y"})
        assert r2.rate == 0
        store.db.close()
        async with await client(tmp_path) as c:
            assert (await c.post(f"/api/models/{ident}/delete", json={})).status_code == 200
            assert (await c.post("/api/models", json={
                "name": "x", "kind": "openai", "model": "m",
                "base_url": "https://a.example/v1", "key": KEY,
            })).status_code == 200

    asyncio.run(check())


def test_attachments_upload_bind_and_context(tmp_path):
    async def check():
        async with await client(tmp_path) as c:
            r = await c.post(
                "/api/attachments",
                files={"file": ("note.txt", "你好附件\n第二行".encode(), "text/plain")},
                data={"sid": "0"},
            )
            assert r.status_code == 200, r.text
            aid = r.json()["id"]
            img = await c.post(
                "/api/attachments",
                files={"file": ("图.png", PNG, "image/png")},
                data={"sid": "0"},
            )
            assert img.status_code == 200 and img.json()["kind"] == "image"
            fake = await c.post(
                "/api/attachments",
                files={"file": ("bad.png", b"not png", "image/png")},
                data={"sid": "0"},
            )
            assert fake.status_code == 400
            html = await c.post(
                "/api/attachments",
                files={"file": ("x.html", b"<script>alert(1)</script>", "text/html")},
                data={"sid": "0"},
            )
            assert html.json()["kind"] == "file"
            ico = await c.post(
                "/api/attachments",
                files={"file": ("svg.svg", b"<svg onload=1>", "image/svg+xml")},
                data={"sid": "0"},
            )
            assert ico.json()["kind"] == "file"
            svg_item = ico.json()
            media = await c.get(f"/api/attachments/{img.json()['id']}")
            assert media.status_code == 200
            assert media.headers["content-type"].startswith("image/png")
            assert media.headers["x-content-type-options"] == "nosniff"
            assert "inline" in media.headers["content-disposition"]
            text = await c.get(f"/api/attachments/{aid}")
            assert "attachment" in text.headers["content-disposition"]
            assert (await c.get(f"/api/attachments/{aid}", headers={"x-linger": ""})).status_code in (200, 403)
            # 空文本 + 附件可以发送
            chat = await c.post(
                "/api/chat",
                json={
                    "provider": "offline",
                    "text": "",
                    "attachments": [aid],
                    "sid": 0,
                },
            )
            assert chat.status_code == 200
            body = (await chat.aread()).decode()
            assert "离线模式不支持读取附件" in body
            rows = (await c.get("/api/history/1")).json()
            assert rows[0]["attachments"][0]["name"] == "note.txt"
            assert (await c.post(f"/api/attachments/{aid}/delete", json={})).status_code == 409
            assert (await c.post(f"/api/attachments/{svg_item['id']}/delete", json={})).status_code == 200
            assert (await c.get("/api/attachments/9999")).status_code == 404
            store = Store(tmp_path)
            notes = store.attachment_notes(rows[0]["id"])
            assert "你好附件" in notes[0]

    asyncio.run(check())


def test_feedback_preferences_and_prompt(tmp_path):
    async def check():
        async with await client(tmp_path) as c:
            r = await c.post(
                "/api/chat",
                json={"provider": "offline", "text": "/帮助", "sid": 0},
            )
            await r.aread()
            rows = (await c.get("/api/history/1")).json()
            mid = [m for m in rows if m["role"] != "user"][0]["id"]
            bad = await c.post("/api/feedback", json={"mid": mid, "rating": 1, "reason": "x" * 301})
            assert bad.status_code == 422
            ok = await c.post(
                "/api/feedback",
                json={"mid": mid, "rating": -1, "reason": "太长"},
            )
            assert ok.status_code == 200
            store = Store(tmp_path)
            text = (store.memory / "USER.md").read_text(encoding="utf8")
            assert f"[反馈 #{mid}] 不满意：太长" in text
            assert store.feedback_rows(5)[0]["rating"] == -1
            store.db.close()
            history = (await c.get("/api/history/1")).json()
            assert history[0].get("feedback") is None
            assert [m for m in history if m["id"] == mid][0]["feedback"]["rating"] == -1
            await c.post("/api/feedback", json={"mid": mid, "rating": 1, "reason": ""})
            text = (Store(tmp_path).memory / "USER.md").read_text(encoding="utf8")
            assert f"[反馈 #{mid}] 满意：" in text and "太长" not in text
            await c.post("/api/feedback", json={"mid": mid, "rating": 0, "reason": ""})
            text = (Store(tmp_path).memory / "USER.md").read_text(encoding="utf8")
            assert f"[反馈 #{mid}]" not in text
            assert (await c.post("/api/feedback", json={"mid": 999, "rating": 1})).status_code == 404

    asyncio.run(check())


def test_feedback_prompt_injection_and_multimodal(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.db.execute("INSERT INTO sessions VALUES(1,'测试')")
    store.add(1, "user", "你好")
    mid = store.add(1, "assistant", "回答")
    store.db.execute(
        "INSERT INTO response_feedback VALUES(?,?,?,?,?)", (mid, 1, 1, "简洁", "now")
    )
    captured = {}

    async def fake(store, provider, messages, allow, **kw):
        captured["messages"] = messages
        yield "好"

    monkeypatch.setattr(agent, "model", fake)
    run = agent.Run(store, 1)
    asyncio.run(run.start("offline", "/摘要"))
    # offline 不发模型；用 openai profile 触发
    store.configure("openai", "m", KEY, None)
    run = agent.Run(store, 1)
    asyncio.run(run.start("openai", "再来一次"))
    assert "简洁" in captured["messages"][0]["content"]
    assert "用户近期对回答的反馈" in captured["messages"][0]["content"]
    store.db.close()


def test_export_restore_and_inspect(tmp_path):
    import maintenance

    from jobs import Jobs

    store = Store(tmp_path)
    Jobs(store)
    store.configure_profile("网关", "openai", "m", KEY, "https://a.example/v1")
    store.db.execute("INSERT INTO sessions VALUES(1,'s')")
    store.add(1, "user", "保留")
    stored = "abc.bin"
    (store.attachment_dir / stored).write_bytes(b"PK\x03\x04" + b"x" * 16)
    (store.attachment_dir / stored).chmod(0o600)
    store.db.execute(
        "INSERT INTO attachments(sid,name,mime,size,kind,text,stored,created) VALUES(1,'a.zip','application/zip',20,'file','',?,?)",
        (stored, "now"),
    )
    store.db.commit()
    (tmp_path / "linger.sqlite").chmod(0o600)
    (tmp_path / "vault.key").chmod(0o600)
    for path in tmp_path.rglob("*"):
        if path.is_file():
            path.chmod(0o600)
        else:
            path.chmod(0o700)
    tmp_path.chmod(0o700)
    assert maintenance.inspect(tmp_path) == []
    blob = maintenance.export(store, "password-123456", include=False)
    doc = json.loads(
        maintenance.vault("password-123456", blob[8:24]).decrypt(blob[24:])
    )
    assert doc["data"]["model_profiles"][0]["secret"] == ""
    assert "attachments/" + stored in doc["files"]
    store.db.close()
    target = tmp_path / "restored"
    import os
    old = os.umask(0o077)
    try:
        maintenance.restore(blob, "password-123456", target)
    finally:
        os.umask(old)
    store2 = Store(target)
    assert store2.rows("SELECT name FROM model_profiles")[0]["name"] == "网关"
    assert store2.rows("SELECT name FROM attachments")[0]["name"] == "a.zip"
    assert (target / "attachments" / stored).is_file()
    assert maintenance.inspect(target) == []
    store2.db.close()


def test_switch_model_keeps_context_and_records_source(tmp_path, monkeypatch):
    calls = []

    async def fake(store, provider, messages, allow):
        calls.append((provider, messages))
        yield "text", f"来自 {provider} 的回答"

    monkeypatch.setattr(agent, "model", fake)

    async def check():
        async with await client(tmp_path) as c:
            created = (
                await c.post(
                    "/api/models",
                    json={
                        "name": "备用网关",
                        "kind": "openai",
                        "model": "gpt-switch",
                        "base_url": "https://gateway.example/v1",
                        "key": KEY,
                    },
                )
            ).json()
            pid = f"profile:{created['id']}"
            store = Store(tmp_path)
            store.db.close()
            await c.post(
                "/api/note",
                json={"name": "USER.md", "original": "", "content": "偏好先给结论"},
            )
            # 第一轮：自定义 profile
            first = await c.post(
                "/api/chat",
                json={"provider": pid, "text": "第一轮问题", "sid": 0},
            )
            assert first.status_code == 200
            await first.aread()
            # 第二轮：同会话切换 OpenAI 标准配置，上下文与记忆应保留
            await c.post(
                "/api/config",
                json={"provider": "openai", "model": "gpt-std", "key": KEY},
            )
            second = await c.post(
                "/api/chat",
                json={"provider": "openai", "text": "第二轮问题", "sid": 1},
            )
            assert second.status_code == 200
            await second.aread()
            provider, messages = calls[-1]
            assert provider == "openai"
            roles = [m["role"] for m in messages]
            assert roles == ["system", "user", "assistant", "user"], roles
            assert "偏好先给结论" in messages[0]["content"]
            assert messages[1]["content"] == "第一轮问题"
            assert messages[2]["content"] == f"来自 {pid} 的回答"
            assert messages[3]["content"] == "第二轮问题"
            history = (await c.get("/api/history/1")).json()
            replies = [m for m in history if m["role"] == "assistant"]
            assert replies[0]["model"] == "备用网关 · gpt-switch"
            assert replies[0]["provider"] == pid
            assert replies[1]["model"] == "OpenAI · gpt-std"
            assert replies[1]["provider"] == "openai"
            # 切到离线指令，历史回复仍保留来源且离线回答有来源
            third = await c.post(
                "/api/chat",
                json={"provider": "offline", "text": "/帮助", "sid": 1},
            )
            assert third.status_code == 200
            await third.aread()
            history = (await c.get("/api/history/1")).json()
            offline_reply = [m for m in history if m["role"] == "assistant"][-1]
            assert offline_reply["provider"] == "offline"
            assert offline_reply["model"] == "离线回答"
            # 删除正在使用的 profile 后，旧配置不可再调用
            await c.post(f"/api/models/{created['id']}/delete", json={})
            stale = await c.post(
                "/api/chat",
                json={"provider": pid, "text": "还能用吗", "sid": 1},
            )
            assert stale.status_code == 400
            assert "不存在" in stale.text
            # 备份恢复包含 message_meta
            store = Store(tmp_path)
            store.db.close()
            import maintenance as m

            blob = m.export(Store(tmp_path), "password-123456", include=False)
            doc = json.loads(
                m.vault("password-123456", blob[8:24]).decrypt(blob[24:])
            )
            assert len(doc["data"]["message_meta"]) == 3
            target = tmp_path / "restored"
            import os

            old = os.umask(0o077)
            try:
                m.restore(blob, "password-123456", target)
            finally:
                os.umask(old)
            restored = Store(target)
            assert len(restored.rows("SELECT * FROM message_meta")) == 3
            restored.db.close()

    asyncio.run(check())


def test_long_attachments_preserve_question(tmp_path, monkeypatch):
    store = Store(tmp_path)
    question = '请比较这四份附件的共同点'
    store.add(1, 'user', question)
    monkeypatch.setattr(store, 'attachment_notes', lambda mid: ['正文' * 1500] * 4)
    summary, recent = store.context(1)
    assert recent[-1]['content'].startswith(question)
    assert len(summary) + len(recent[-1]['content']) <= 10000
    store.db.close()
