"""本机只读状态推送。慢速页面只保留最新状态，不阻塞正文或任务。"""

import asyncio
import re
from contextlib import suppress

from fastapi import WebSocket, WebSocketDisconnect


class Presence:
    def __init__(self, app):
        self.listeners = set()
        self.live = {}
        app.websocket("/api/presence")(self.listen)

    def snapshot(self, end="idle"):
        # 同时运行时优先暴露待审批动作，其次前台对话、后台任务。
        values = list(self.live.values())
        state, tool = max(
            reversed(values),
            key=lambda v: (v[0] == "waiting", v[0] != "background"),
            default=(end, ""),
        )
        return dict(state=state, tool=tool)

    def update(self, key, state, tool=""):
        if state in ("done", "error", "idle"):
            self.live.pop(key, None)
        else:
            if self.live.get(key) == (state, tool):
                return
            self.live[key] = (state, tool)
        self.publish(self.snapshot(state))

    def publish(self, event):
        for queue in self.listeners:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)

    def chat(self, key, event, tool):
        kind = event["kind"]
        if kind == "text":
            if self.live.get(key) == ("typing", ""):
                self.publish(self.snapshot())
            else:
                self.update(key, "typing")
        elif kind == "state":
            state = {
                "思考中": "thinking",
                "工作中": "working",
                "等待确认": "waiting",
                "连接异常，重试中": "warming",
            }.get(event["value"])
            if state:
                self.update(key, state, tool if state in ("waiting", "working") else "")

    async def listen(self, ws: WebSocket):
        host = ws.headers.get("host", "")
        if (
            not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d+)?", host)
            or ws.headers.get("origin") != "http://" + host
        ):
            await ws.close(code=1008)
            return
        await ws.accept()
        queue = asyncio.Queue(16)
        self.listeners.add(queue)
        queue.put_nowait(self.snapshot())

        async def send():
            while True:
                await ws.send_json(await queue.get())

        task = asyncio.create_task(send())
        try:
            # 客户端不能设置运行状态。
            if (await ws.receive())["type"] != "websocket.disconnect":
                await ws.close(code=1008)
        finally:
            self.listeners.discard(queue)
            task.cancel()
            with suppress(asyncio.CancelledError, WebSocketDisconnect, OSError):
                await task
