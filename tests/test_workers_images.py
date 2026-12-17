import asyncio
import base64
import httpx
import pytest
import agent
from storage import Store
import workers_images as images
from test_stage3 import scenario

TOKEN = "synthetic-workers-only"
ACCOUNT = "f" * 32


def test_protocol_and_fallback(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.image_token = TOKEN
    store.image_account = ACCOUNT
    provider = images.WorkersAI(store, "test", lambda msg: None)
    events = []

    async def send(self, request, **kwargs):
        data = await request.aread()
        events.append((request.url.path, data))
        assert request.headers["authorization"] == "Bearer " + TOKEN
        if request.url.path.endswith(images.WRITER):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "response": {"hair": "blue", "style": "", "accessories": "-"}
                    }
                },
            )
        if request.url.path.endswith(images.KLEIN):
            assert "multipart/form-data" in request.headers["content-type"]
            return httpx.Response(503)
        assert request.url.path.endswith(images.SCHNELL)
        return httpx.Response(200, json={"result": {"image": "fixture"}})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)

    async def check():
        old = dict(style="a", hair="b", accessories="c")
        assert await provider.profile("edit", old) == dict(style="a", hair="blue")
        assert old["hair"] == "b"
        assert await provider.image("prompt", "") == "fixture"
        assert b"input_image_0" not in events[1][1]
        with pytest.raises(images.Unavailable):
            await provider.image("edit", base64.b64encode(b"fixture").decode())
        assert b'name="input_image_0"' in events[-1][1] and len(events) == 4
        monkeypatch.setattr(images, "LIMIT", 1)
        with pytest.raises(images.ImageError, match="额度"):
            await provider.image("prompt", "")
        assert len(events) == 4

    asyncio.run(check())


def test_settings_and_terminal(tmp_path, monkeypatch):
    async def timeout(self, *args):
        raise asyncio.TimeoutError

    monkeypatch.setattr(images.WorkersAI, "profile", timeout)

    async def check(c, get, post, wait):
        path = "character/tasks"
        cfg = "character/settings"
        assert (await c.post(path, json={"text": "x"})).status_code == 403
        assert (
            await c.post(path, json={"text": "x", "consent": True})
        ).status_code == 409
        saved = await post(cfg, account=ACCOUNT, token=TOKEN)
        assert saved["configured"] and TOKEN not in str(saved)
        assert TOKEN.encode() not in (tmp_path / "workers.enc").read_bytes()
        store = Store(tmp_path)
        assert store.image_token == TOKEN
        first, tail = agent.safe_chunk(store, "abc" + TOKEN[:5])
        last, tail = agent.safe_chunk(store, tail + TOKEN[5:])
        assert first + last == "abc[密钥]" and not tail
        key = (await post(path, text="fixture", consent=True))["id"]
        await asyncio.sleep(0.05)
        assert (await get(path + "/" + key))["status"] == "timeout"
        await post(path + "/" + key + "/cancel")
        items = await get("activity")
        assert len(items) == 1
        item = await post("activity/" + str(items[0]["id"]) + "/open")
        assert item["image_task"] == "candidates" and item["design"] == key
        assert not (await post(cfg, forget=True))["configured"]

    asyncio.run(scenario(tmp_path, check))


def test_cancel_disconnects_image_request(tmp_path, monkeypatch):
    # 真正的回环 TCP 连接，使用合成配置。服务端不返回响应，必须由取消关闭连接。
    async def check(c, get, post, wait):
        connected = asyncio.Event()
        closed = asyncio.Event()

        async def receive(reader, writer):
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(
                int(x.split(b":")[1])
                for x in headers.lower().splitlines()
                if x.startswith(b"content-length:")
            )
            await reader.readexactly(length)
            connected.set()
            if await reader.read() == b"":
                closed.set()
            writer.close()

        async with await asyncio.start_server(receive, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            original = images.WorkersAI.__init__

            def init(self, *args):
                original(self, *args)
                self.url = f"http://127.0.0.1:{port}/"

            async def fake(self, *args):
                return {"subject": "fixture"}

            monkeypatch.setattr(images.WorkersAI, "__init__", init)
            monkeypatch.setattr(images.WorkersAI, "profile", fake)
            await post("character/settings", account=ACCOUNT, token=TOKEN)
            key = (await post("character/tasks", text="fixture", consent=True))["id"]
            await asyncio.wait_for(connected.wait(), 3)
            result = await post("character/tasks/" + key + "/cancel")
            assert result["status"] == "cancelled"
            await asyncio.wait_for(closed.wait(), 3)
            assert (await get("health"))["jobs"] == 0
            assert len(await get("activity")) == 1

    asyncio.run(scenario(tmp_path, check))


def test_model_selection_and_legacy_settings(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.image_key.write_bytes(store.cipher.encrypt(f"{ACCOUNT}\n{TOKEN}".encode()))
    events = []

    original = httpx.AsyncClient.send

    async def send(self, request, **kwargs):
        if request.url.host != "api.cloudflare.com":
            return await original(self, request, **kwargs)
        events.append((request.url.path, await request.aread()))
        return httpx.Response(200, json={"result": {"image": "fixture"}})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)

    async def check(c, get, post, wait):
        path = "character/settings"
        assert (await get(path))["model"] == "klein"
        assert (
            await c.post(path, json={"account": ACCOUNT, "model": "bad"})
        ).status_code == 422
        await post(path, account=ACCOUNT, model="schnell")
        restored = Store(tmp_path)
        assert restored.image_token == TOKEN and restored.image_model == "schnell"
        provider = images.WorkersAI(restored, "test", lambda _: None)
        await provider.image("new", "")
        await provider.image("edit", base64.b64encode(b"fixture").decode())
        assert events[0][0].endswith(images.SCHNELL) and b'"steps":4' in events[0][1]
        assert events[1][0].endswith(images.KLEIN) and b"input_image_0" in events[1][1]
        await post(path, account=ACCOUNT, model="klein")
        await images.WorkersAI(Store(tmp_path), "test", lambda _: None).image("new", "")
        assert events[2][0].endswith(images.KLEIN)
        assert images.usage(restored) == 271.37

    asyncio.run(scenario(tmp_path, check))


def test_blank_attributes_and_review(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.image_model = "schnell"
    client = images.WorkersAI(store, "demo", lambda phase: None)
    text = "紫发星星发夹薄荷绿卫衣"
    events = []
    answer = {"first": ["hair", "accessories", "clothing"], "second": []}

    async def run(model, units, **kwargs):
        events.append(model)
        if model == images.WRITER:
            return {
                "response": {
                    "hair": "purple hair",
                    "accessories": "star hair clip",
                    "clothing": "mint green hoodie",
                }
            }
        if model == images.SCHNELL:
            prompt = kwargs["json"]["prompt"]
            for part in (
                "Character:",
                "Hair: purple hair",
                "Clothing: mint green hoodie",
                "Accessories: star hair clip",
                "Background:",
                text,
                "Pose:",
            ):
                assert part in prompt[:2048]
            return {"image": "fixture"}
        assert model == images.VISION
        content = kwargs["json"]["messages"][1]["content"]
        assert len(content) == 3 and text in content[0]["text"]
        assert all(
            part["image_url"]["url"].endswith(",preview") for part in content[1:]
        )
        return {"choices": [{"message": {"content": images.json.dumps(answer)}}]}

    async def normalize(raw):
        return {"reference": "preview", "png": raw}

    monkeypatch.setattr(client, "run", run)
    monkeypatch.setattr(images, "normalize", normalize)

    def generate():
        return asyncio.run(
            images.generate(
                client,
                dict(text=text, kind="candidates", review=True),
                {},
                lambda phase: None,
            )
        )

    checked = generate()
    assert events == [images.WRITER, images.SCHNELL, images.SCHNELL, images.VISION]
    assert "发色" in checked["checks"][0] and "配饰" in checked["checks"][0]
    assert "未发现明显偏差" in checked["checks"][1]
    answer.clear()
    fallback = generate()
    assert len(fallback["candidates"]) == 2 and "未完成" in fallback["checks"][0]
    events.clear()
    late = asyncio.run(
        images.generate(
            client,
            dict(text=text, kind="candidates", review=True),
            {},
            lambda phase: None,
            deadline=0,
        )
    )
    assert events == [images.WRITER, images.SCHNELL, images.SCHNELL]
    assert len(late["candidates"]) == 2 and "未完成" in late["checks"][0]
    store.db.close()
