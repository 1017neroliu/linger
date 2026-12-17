"""使用合成配置核对 Meta 服务隔离，禁止真实出站。"""

import asyncio
import httpx
import agent
from storage import Store
from test_stage3 import scenario

KEY = "LLM|temporary-muse-only"


def test_muse_isolation(tmp_path, monkeypatch):
    original = httpx.AsyncClient.send
    calls = []

    async def intercept(self, request, **kwargs):
        if request.url.host == "localhost":
            return await original(self, request, **kwargs)
        calls.append(request.url.host)
        return httpx.Response(401, text=KEY)

    monkeypatch.setattr(httpx.AsyncClient, "send", intercept)

    async def check(c, get, post, wait):
        cfg = "character/settings"
        tasks = "character/tasks"
        await post(cfg, account="a" * 32, token="temporary-cf-token", model="schnell")
        cf = (tmp_path / "workers.enc").read_bytes()
        saved = await post(cfg, provider="muse", token=KEY)
        assert (
            saved["configured"]
            and saved["provider"] == "muse"
            and KEY not in str(saved)
        )
        assert KEY.encode() not in (tmp_path / "muse.enc").read_bytes()
        restored = Store(tmp_path)
        assert restored.image_service == "muse" and restored.muse_token == KEY
        assert KEY not in restored.clean(KEY)
        a, b = agent.safe_chunk(restored, KEY[:8])
        rest, _ = agent.safe_chunk(restored, b + KEY[8:])
        assert a + rest == "[密钥]"
        restored.db.close()
        assert (
            await c.post(tasks, json={"text": "test", "consent": True})
        ).status_code == 409
        ident = (await post(tasks, provider="muse", text="test", consent=True))["id"]
        for _ in range(50):
            item = await get(tasks + "/" + ident)
            if item["status"] == "error":
                break
            await asyncio.sleep(0.02)
        assert "Meta 鉴权失败" in item["detail"] and KEY not in str(item)
        await asyncio.sleep(0.01)
        await post(cfg, provider="cloudflare", account="a" * 32)
        assert (
            await c.post(tasks, json={"retry_of": ident, "consent": True})
        ).status_code == 409
        assert await get("character/latest") is None
        assert (await post(cfg, provider="muse"))["configured"]
        cleared = await post(cfg, provider="muse", forget=True)
        assert not cleared["configured"] and not (tmp_path / "muse.enc").exists()
        assert (tmp_path / "workers.enc").read_bytes() == cf and cleared[
            "model"
        ] == "schnell"
        assert calls == ["api.meta.ai"]

    asyncio.run(scenario(tmp_path, check))
