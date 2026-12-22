"""独立合成库的限时稳定性检查。每分钟跑四个并发提醒并验证唯一投递。"""

import argparse
import asyncio
import json
import os
import resource
import tempfile
import time
from pathlib import Path
from jobs import Job, Jobs
from storage import Store
from recall import search


async def run(root, hours, interval):
    start = time.monotonic()
    deadline = start + hours * 3600
    s = Store(root)
    jobs = Jobs(s)
    cycles = 0
    try:
        while True:
            ids = [
                jobs.create(Job(kind="reminder", text=f"soak_{cycles}_{n}"))["id"]
                for n in range(4)
            ]
            jobs.tick()
            assert len(jobs.running) == 4
            await asyncio.wait_for(asyncio.gather(*list(jobs.running.values())), 20)
            await asyncio.sleep(0)
            assert (
                len(
                    s.rows(
                        "SELECT DISTINCT job FROM activity_links WHERE job IN (?,?,?,?)",
                        *ids,
                    )
                )
                == 4
            )
            assert (
                len(
                    s.rows(
                        "SELECT item FROM activity_links WHERE job IN (?,?,?,?)", *ids
                    )
                )
                == 4
            )
            token = f"checkpoint_{cycles}"
            s.add(1, "user", token)
            assert search(s, token)[0]["text"] == token
            cycles += 1
            elapsed = time.monotonic() - start
            if cycles == 1 or cycles % 60 == 0 or time.monotonic() >= deadline:
                print(
                    json.dumps(
                        dict(
                            cycles=cycles,
                            hours=round(elapsed / 3600, 4),
                            rss_peak_kib=resource.getrusage(
                                resource.RUSAGE_SELF
                            ).ru_maxrss,
                            fd=len(os.listdir("/proc/self/fd")),
                            queue=s.db.execute(
                                "SELECT count(*) FROM recall_queue"
                            ).fetchone()[0],
                            done=time.monotonic() >= deadline,
                        )
                    ),
                    flush=True,
                )
            if time.monotonic() >= deadline:
                break
            if cycles % 120 == 0:
                s.db.close()
                s = Store(root)
                jobs = Jobs(s)
            await asyncio.sleep(min(interval, max(0, deadline - time.monotonic())))
    finally:
        s.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=0)
    parser.add_argument("--interval", type=float, default=60)
    args = parser.parse_args()
    if not 0 <= args.hours <= 168 or args.interval < 1:
        parser.error("时长需在 0 至 168 小时，间隔至少一秒")
    with tempfile.TemporaryDirectory(prefix="linger-soak-") as root:
        asyncio.run(run(Path(root), args.hours, args.interval))
