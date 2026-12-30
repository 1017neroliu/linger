"""独立临时库运行真实调度器，记录非静默本机提醒到达收件箱的延迟。"""

import asyncio
import json
import tempfile
import time
from core.quality_events import summary
from jobs import Jobs, Job
from storage import Store


async def measure(root):
    store = Store(root)
    jobs = Jobs(store)
    store.db.execute("UPDATE rhythm SET start=0,end=0,cap=3")
    start = time.time() + 1
    for n in range(100):
        jobs.create(Job(kind="reminder", text=f"合成提醒 {n}", due=start + n * 0.18))
    task = asyncio.create_task(jobs.serve())
    try:
        while time.time() < start + 30 and not task.done():
            if (
                store.db.execute(
                    "SELECT count(*) FROM activity_items WHERE kind='提醒'"
                ).fetchone()[0]
                >= 100
            ):
                break
            await asyncio.sleep(0.2)
        result = summary(store)
        print(json.dumps(result, ensure_ascii=False))
        assert result["inbox"][1] == 100 and result["inbox"][0] <= 3000
        assert (
            store.db.execute(
                "SELECT count(DISTINCT job) FROM activity_links"
            ).fetchone()[0]
            == 100
        )
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        store.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(measure(root))
