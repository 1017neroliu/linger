import asyncio
from contextlib import asynccontextmanager

import httpx
import uvicorn

from app import create_app


@asynccontextmanager
async def server(root):
    instance = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(instance.serve())
    try:
        for _ in range(500):
            if instance.started:
                break
            if task.done():
                await task
                raise RuntimeError("启动失败")
            await asyncio.sleep(0.02)
        port = instance.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        instance.should_exit = True
        await task


async def fire(client):
    response = await client.post(
        "jobs", json=dict(kind="reminder", text="真实入箱核验")
    )
    response.raise_for_status()
    ident = response.json()["id"]
    for _ in range(120):
        rows = (await client.get("jobs")).raise_for_status().json()
        job = next(row for row in rows if row["id"] == ident)
        if job["status"] == "完成":
            assert job["due"] is None
            return ident
        await asyncio.sleep(0.05)
    raise AssertionError("等待触发超时")


def test_real_http_restart(tmp_path):
    async def check():
        for first in (True, False):
            async with server(tmp_path) as url, httpx.AsyncClient(
                base_url=url + "/api/", headers={"X-Linger": "1"}, trust_env=False
            ) as client:
                if first:
                    ident = await fire(client)
                today = (await client.get("today")).raise_for_status().json()
                assert len(today["reminders"]) == 1
                item = today["reminders"][0]
                assert (
                    item["id"] == ident
                    and item["status"] == "完成"
                    and item["activity_id"]
                )
                assert today["pending"] == 1

    asyncio.run(check())


def test_invalid_time_and_legacy_review(tmp_path):
    from storage import Store

    async def check():
        async with server(tmp_path) as url, httpx.AsyncClient(
            base_url=url + "/api/", headers={"X-Linger": "1"}, trust_env=False
        ) as client:
            for provider in ["offline", "ollama"]:
                response = await client.post(
                    "chat",
                    json=dict(
                        text="每天晚上12点提醒我交稿",
                        unified=True,
                        auto_route=True,
                        provider=provider,
                    ),
                )
                assert response.status_code == 400 and "24 小时制" in response.text
            request = dict(kind="reminder", text="核对", cron="0 8 * * *")
            assert (
                await client.post("jobs", json=dict(request, quiet=True))
            ).status_code == 400
            assert (await client.get("jobs")).json() == []
            ident = (await client.post("jobs", json=request)).json()["id"]
            s = Store(tmp_path)
            s.db.execute("UPDATE jobs SET quiet=1")
            s.db.close()
            assert (await client.get("today")).json()["legacy_quiet"] == 1
            path = f"jobs/{ident}/confirm-reminder"
            assert (await client.post(path, json=dict(runs=1))).status_code == 409
            assert (await client.post(path, json=dict(runs=0))).status_code == 200
            assert (await client.get("today")).json()["legacy_quiet"] == 0
            assert (await client.post(path, json=dict(runs=0))).status_code == 409

    asyncio.run(check())
