import asyncio
import time
import jobs
from test_stage3 import scenario


def test_job_timeout_and_retry(tmp_path, monkeypatch):
    async def answer(self, j):
        if j["runs"] == 0:
            raise asyncio.TimeoutError
        if j["runs"] == 1:
            raise ValueError("protocol")
        return "ok"

    monkeypatch.setattr(jobs.Jobs, "answer", answer)

    async def check(c, get, post, wait):
        key = (
            await post("jobs", kind="reminder", text="protocol", due=time.time() + 0.2)
        )["id"]
        for n, kind in enumerate(["执行超时", "执行失败", "提醒", "提醒"], 1):
            await wait(key, n)
            r = (await get("activity"))[0]
            assert r["kind"] == kind
            entry = await post(f"activity/{r['id']}/open")
            assert entry["job"] == key and entry["runs"] == n
            if n < 4:
                await post(f"jobs/{key}/again", runs=n)

    asyncio.run(scenario(tmp_path, check))
