"""可选的本机 ONNX 中文编码器，仅加载显式指定并验证的本机文件。"""

import asyncio
import hashlib
import os
import re
from pathlib import Path

from memory import index

SCHEMA = """
CREATE TABLE IF NOT EXISTS recall_embeddings(doc INTEGER PRIMARY KEY, digest TEXT, version TEXT, value BLOB);
CREATE TRIGGER IF NOT EXISTS recall_embedding_delete AFTER DELETE ON recall_docs BEGIN
 DELETE FROM recall_embeddings WHERE doc=old.id;
END;
"""


class Encoder:
    def __init__(self, folder: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model = folder / "model.onnx"
        tokenizer = folder / "tokenizer.json"
        digest = hashlib.sha256()
        for path in (model, tokenizer):
            with path.open("rb") as f:
                for block in iter(lambda: f.read(1024 * 1024), b""):
                    digest.update(block)
        if digest.hexdigest() != os.getenv("LINGER_EMBED_SHA256"):
            raise ValueError("模型校验失败")
        self.version = "cls-l2-512:" + digest.hexdigest()
        self.np = np
        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(model), sess_options=options, providers=["CPUExecutionProvider"]
        )

    def encode(self, texts):
        np = self.np
        items = self.tokenizer.encode_batch(texts)
        names = {
            "input_ids": "ids",
            "attention_mask": "attention_mask",
            "token_type_ids": "type_ids",
        }
        feed = {
            item.name: np.asarray(
                [getattr(t, names[item.name]) for t in items], dtype=np.int64
            )
            for item in self.session.get_inputs()
        }
        data = self.session.run(None, feed)[0]
        if data.ndim == 3:
            data = data[:, 0, :]
        if data.ndim != 2 or not np.isfinite(data).all():
            raise ValueError("嵌入输出不可用")
        return (
            data / np.maximum(np.linalg.norm(data, axis=1, keepdims=True), 1e-12)
        ).astype("float32")


async def fill(store, encoder):
    cache = {}
    cursor = 0
    while rows := store.rows(
        """SELECT d.* FROM recall_docs d LEFT JOIN recall_embeddings e ON d.id=e.doc
        WHERE d.id>? AND (e.doc IS NULL OR e.version!=? OR e.digest!=d.digest) ORDER BY d.id LIMIT 32""",
        cursor,
        encoder.version,
    ):
        cursor = rows[-1]["id"]
        docs = [
            (row["id"], doc)
            for row in rows
            if (doc := index.resolve(store, row, cache))
        ]
        if not docs:
            continue
        vectors = await asyncio.to_thread(
            encoder.encode, [doc["text"] for _, doc in docs]
        )
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            for (ident, doc), value in zip(docs, vectors, strict=True):
                db.execute(
                    """INSERT OR REPLACE INTO recall_embeddings SELECT id,digest,?,? FROM recall_docs WHERE id=? AND digest=?""",
                    (encoder.version, value.tobytes(), ident, doc["digest"]),
                )
        cache.clear()
        await asyncio.sleep(0.02)


async def maintain(store):
    folder = os.getenv("LINGER_EMBED_DIR")
    if not folder or os.getenv("LINGER_RECALL") == "legacy":
        return
    from core.model_roles import selected

    try:
        while True:
            if selected(store, "embed") != "auto":
                store.encoder = None
                store.embedding_status = "本机关键词检索 · 未启用语义模型"
                await asyncio.sleep(5)
                continue
            if store.encoder is None:
                store.embedding_status = "正在加载本机语义模型"
                encoder = await asyncio.to_thread(Encoder, Path(folder))
            else:
                encoder = store.encoder
            await fill(store, encoder)
            store.encoder = encoder
            store.embedding_status = "本机混合检索 · 新记录优先使用关键词"
            from runtime import success
            success()
            await asyncio.sleep(15)
    except Exception:
        store.encoder = None
        store.embedding_status = "本机语义模型不可用，已退回关键词检索"


def nearest(store, query, encoder):
    import numpy as np

    # 中文同义句和短标识符的相似度分布不同，标识符维持高阈值。
    threshold = 0.4 if re.search(r"[一-龥]", query) else 0.6
    q = encoder.encode(["为这个句子生成表示以用于检索相关文章：" + query])[0]
    cursor = store.db.execute(
        "SELECT doc,value FROM recall_embeddings WHERE version=?", (encoder.version,)
    )
    best = []
    while rows := cursor.fetchmany(1024):
        matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="float32").reshape(
            len(rows), len(q)
        )
        scores = np.einsum("ij,j->i", matrix, q)
        best.extend(
            (float(scores[i]), rows[i][0])
            for i in scores.argsort()[-40:]
            if scores[i] >= threshold
        )
        best = sorted(best, reverse=True)[:40]
    cache = {}
    for _, ident in best:
        row = store.db.execute(
            "SELECT * FROM recall_docs WHERE id=?", (ident,)
        ).fetchone()
        if row and (doc := index.resolve(store, row, cache)):
            yield doc


def merge(keyword, semantic, limit=8):
    scores = {}
    docs = {}
    for results in (keyword, semantic):
        for rank, doc in enumerate(results, 1):
            key = doc["digest"]
            docs[key] = doc
            scores[key] = scores.get(key, 0) + 1 / (60 + rank)
    return [docs[k] for k in sorted(scores, key=scores.get, reverse=True)[:limit]]
