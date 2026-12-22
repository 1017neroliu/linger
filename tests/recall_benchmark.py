"""仅对临时合成数据执行，输出 JSONL。PYTHONPATH=. .venv/bin/python tests/recall_benchmark.py"""

import json
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

import recall
from memory import index
from storage import Store


def measure(size):
    with tempfile.TemporaryDirectory() as temp:
        store = Store(temp)
        db = store.db
        db.execute("BEGIN")
        db.executemany(
            "INSERT INTO messages(sid,role,content) VALUES(1,'user',?)",
            ((f"项目进度 记忆检索 item_{i} 第{i%365}天",) for i in range(size)),
        )
        db.commit()
        target = f"item_{size//2}"
        result = {"size": size}

        def timed(name, fn):
            start = time.perf_counter()
            value = fn()
            result[name] = round((time.perf_counter() - start) * 1000, 2)
            return value

        if size <= 100000:
            assert timed("old_ms", lambda: recall.legacy_search(store, target))
        timed("build_ms", lambda: index.sync(store))
        for kind, query in [("unique", target), ("common", "记忆检索")]:
            samples = []
            for _ in range(20):
                start = time.perf_counter()
                assert recall.search(store, query)
                samples.append((time.perf_counter() - start) * 1000)
            result[kind + "_p95_ms"] = round(
                statistics.quantiles(samples, n=20, method="inclusive")[-1], 2
            )
        store.add(1, "user", "incremental_marker")
        assert timed("update_ms", lambda: recall.search(store, "incremental_marker"))
        result["sqlite_mib"] = round(
            Path(temp, "linger.sqlite").stat().st_size / 2**20, 2
        )
        result["peak_rss_mib"] = round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2
        )
        db.close()
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    for size in map(int, sys.argv[1:] or [10000, 100000, 1000000]):
        measure(size)
