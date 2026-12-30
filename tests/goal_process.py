"""跨进程用例的中断点只存在于测试进程。"""

import asyncio
import os
import sys
from pathlib import Path
from datetime import date, datetime, timedelta

import httpx
from app import create_app
from core import goal_service, goal_chat
from storage import Store
from test_goal_service import chat


async def run(root, phase):
    monday = date.today() + timedelta(days=7 - date.today().weekday())

    class ReplayDay(date):
        @classmethod
        def today(cls):
            return monday + timedelta(days={"day2": 1, "day3": 2}.get(phase, 0))

    goal_chat.date = goal_service.date = ReplayDay
    app = create_app(root)
    store = Store(root)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost/api/",
        headers={"X-Linger": "1"},
    ) as client:
        if phase == "start":
            sid, reply = await chat(client, "周五给客户演示，帮我准备，别联系客户")
            assert sid and "性能" in reply
            due = datetime.combine(
                monday + timedelta(days=4), datetime.min.time()
            ).replace(hour=10)
            (
                await client.post(
                    "jobs",
                    json=dict(
                        kind="reminder", text="客户演示", sid=sid, due=due.timestamp()
                    ),
                )
            ).raise_for_status()
            return
        g = goal_service.read(store, 1)
        if phase == "generation":
            goal_service.compose = lambda g: os._exit(71)
        if phase == "save":
            goal_service.saved = lambda *a: os._exit(72)
        if phase == "return":

            @app.middleware("http")
            async def drop(request, call_next):
                response = await call_next(request)
                assert response.status_code == 200
                os._exit(73)

        if phase == "day2":
            sid = g["sid"]
            assert (
                "确认改期" in (await chat(client, "改到下周三，性能数据还没来", sid))[1]
            )
            assert "性能数据" in (await chat(client, "确认改期", sid))[1]
            updated = goal_service.read(store, 1)
            assert updated["due_at"] == (monday + timedelta(days=9)).isoformat()
            assert updated["changes"][0]["before"] == updated["reminders"][0]["due"]
            return
        if phase == "day3":
            sid = g["sid"]
            assert "初稿" in (await chat(client, "上次到哪了", sid))[1]
            reply = (await chat(client, "演示取消了，谢谢", sid))[1]
            assert "已取消" in reply and "#1 客户演示" in reply
            return
        res = await client.patch(
            "goals/1",
            json=dict(
                action="generate",
                focus="性能",
                request_id="replay",
                expected_revision=1,
            ),
        )
        value = res.raise_for_status().json()
        assert value["version"] == 1 and len(value["steps"]) == 3


if __name__ == "__main__":
    asyncio.run(run(Path(os.environ["LINGER_DATA"]), sys.argv[1]))
