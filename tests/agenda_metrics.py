"""隔离模型与外部通知，测量真实 SQLite 提交后的本地入箱上界。"""

import asyncio
import json
import tempfile
import time
import math
from unittest.mock import patch

from jobs import Job, Jobs
from storage import Store


def stats(values):
    return {
        "n": len(values),
        "p95_ms": round(sorted(values)[math.ceil(len(values) * 0.95) - 1] * 1000, 3),
        "max_ms": round(max(values) * 1000, 3),
    }


async def measure(root):
    store = Store(root)
    queue = Jobs(store)
    store.db.execute("UPDATE rhythm SET start=0,end=0,cap=3")
    # SQLite trace 在语句执行前触发。BEGIN 到下一条语句包含获取写锁及 Python 调用开销。
    locks = []
    started = None

    def trace(sql):
        nonlocal started
        current = time.monotonic()
        if started is not None:
            locks.append(current - started)
        started = current if sql == "BEGIN IMMEDIATE" else None

    store.db.set_trace_callback(trace)
    busy = 0

    async def slow(*args):
        nonlocal busy
        busy += 1
        await asyncio.sleep(6)
        busy -= 1
        yield "text", "模拟慢分析"

    for _ in range(4):
        queue.create(Job(kind="agent", text="慢分析", provider="ollama"))
    delays, lag, sql = [], [], []
    with patch("jobs.model", slow):
        service = asyncio.create_task(queue.serve())
        try:
            await asyncio.sleep(0.1)
            assert busy == 4
            start = time.time() + 0.5
            due = {}
            for i in range(100):
                stamp = start + 0.04 * i
                ident = queue.create(Job(kind="reminder", text=f"本机 {i}", due=stamp))[
                    "id"
                ]
                due[ident] = stamp
            seen = set()
            concurrent = 0
            before = time.monotonic()
            while len(seen) < 100 and time.time() < start + 25:
                await asyncio.sleep(0.01)
                now = time.monotonic()
                lag.append(max(0, now - before - 0.01))
                rows = store.rows(
                    "SELECT job FROM activity_links l JOIN activity_items a ON l.item=a.id WHERE kind='提醒'"
                )
                sql.append(time.monotonic() - now)
                stamp = time.time()
                for row in rows:
                    ident = row["job"]
                    if ident not in seen:
                        delays.append(stamp - due[ident])
                        concurrent += int(busy == 4)
                        seen.add(ident)
                before = time.monotonic()
            assert len(seen) == 100
        finally:
            service.cancel()
            await asyncio.gather(service, return_exceptions=True)
    store.db.close()
    store = Store(root)
    restarted = Jobs(store)
    restarted.tick()
    await asyncio.gather(*restarted.running.values())
    count = store.db.execute(
        "SELECT count(*) FROM activity_items WHERE kind='提醒'"
    ).fetchone()[0]
    store.db.close()
    print(
        json.dumps(
            dict(
                inbox=stats(delays),
                loop=stats(lag),
                sql=stats(sql),
                begin_immediate=stats(locks),
                during_four=concurrent,
                duplicates=count - 100,
            )
        )
    )
    assert count == concurrent == 100 and stats(delays)["p95_ms"] <= 3000


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(measure(root))
