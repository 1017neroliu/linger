"""真实时钟验收，运行约 125 秒。"""

import asyncio
import tempfile
import time

from jobs import Job, Jobs
from storage import Store


async def check(root):
    store = Store(root)
    jobs = Jobs(store)
    start = time.time()
    jobs.create(Job(kind="reminder", text="two minutes", due=start + 120))
    cron = jobs.create(Job(kind="reminder", text="every minute", cron="* * * * *"))
    task = asyncio.create_task(jobs.serve())
    while time.time() - start < 124:
        await asyncio.sleep(0.5)
        for r in store.rows("SELECT id,content FROM messages WHERE role='delivery'"):
            print(round(time.time() - start, 2), r["content"], flush=True)
            store.db.execute("UPDATE messages SET role='seen' WHERE id=?", (r["id"],))
    await jobs.cancel(cron["id"])
    results = store.rows("SELECT id,runs,status FROM jobs ORDER BY id")
    assert (
        results[0]["runs"] == 1
        and results[1]["runs"] >= 2
        and results[1]["status"] == "已取消"
    )
    print(results, flush=True)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


with tempfile.TemporaryDirectory() as root:
    asyncio.run(check(root))
