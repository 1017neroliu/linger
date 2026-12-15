"""支持流式存档与由用户发起的纯文本续写。"""

import asyncio
import time


def continuation(body):
    return [
        dict(role="assistant", content=body),
        dict(
            role="user",
            content="上条回答意外中断。请从最后一个字符之后继续原任务，直接输出缺失的后文，不重复已有内容，不重写开头，不调用工具。",
        ),
    ]


async def until_stalled(coro, timeout, progress):
    task = asyncio.create_task(coro)
    try:
        while True:
            remaining = max(0, progress() + timeout - time.monotonic())
            done, _ = await asyncio.wait({task}, timeout=remaining)
            if done:
                return task.result()
            if time.monotonic() - progress() >= timeout:
                raise asyncio.TimeoutError
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
