"""测量向量扫描开销，不评估检索准确率。文档使用固定随机向量，查询使用实际编码器。"""

import tempfile
import time
from pathlib import Path
from statistics import quantiles
import os
import numpy as np
from memory import semantic
from storage import Store
import recall


def measure(root):
    store = Store(root)
    model = semantic.Encoder(Path(os.environ["LINGER_EMBED_DIR"]))
    dim = len(model.encode(["本地模型"])[0])
    rng = np.random.default_rng(388)
    with store.db as db:
        db.execute("BEGIN")
        for offset in range(0, 100000, 1000):
            values = rng.standard_normal((1000, dim), dtype=np.float32)
            values /= np.linalg.norm(values, axis=1, keepdims=True)
            db.executemany(
                "INSERT INTO recall_embeddings VALUES(?,?,?,?)",
                [
                    (i + offset + 1, "synthetic", model.version, v.tobytes())
                    for i, v in enumerate(values)
                ],
            )
    store.encoder = model
    timings = []
    for i in range(21):
        start = time.perf_counter()
        recall.search(store, "本地检索方案")
        timings.append((time.perf_counter() - start) * 1000)
        assert store.encoder is model
    print(
        f'dimension={dim} rows=100000 cold_ms={timings[0]:.1f} p95_ms={quantiles(timings[1:],n=20,method="inclusive")[18]:.1f}'
    )
    store.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        measure(tmp)
