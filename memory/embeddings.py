"""OpenAI 兼容 Embeddings，授权后增量索引可检索记忆，按绑定隔离向量。"""

import asyncio
from array import array
import heapq
import math
import os
import sqlite3

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

import budget
from memory import index, semantic, service_profiles

PAUSE_SCHEMA = """CREATE TABLE IF NOT EXISTS recall_pause(
 id INTEGER PRIMARY KEY CHECK(id=1),version TEXT NOT NULL,error TEXT NOT NULL,blocked INTEGER NOT NULL);"""
SCHEMA = (
    PAUSE_SCHEMA
    + """CREATE TABLE IF NOT EXISTS recall_service_vectors(
 doc INTEGER PRIMARY KEY, digest TEXT NOT NULL, version TEXT NOT NULL, value BLOB NOT NULL);
CREATE TRIGGER IF NOT EXISTS recall_service_delete AFTER DELETE ON recall_docs BEGIN
 DELETE FROM recall_service_vectors WHERE doc=old.id;
END;"""
)


class DimensionChanged(ValueError):
    pass


def block_reason(exc):
    if isinstance(exc, DimensionChanged):
        return "模型维度变化，请重建索引"
    if isinstance(exc, budget.BudgetExceeded):
        return "预算不足，请核对后继续索引"
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
        401,
        402,
        403,
        404,
        429,
    ):
        return f"向量服务返回 HTTP {exc.response.status_code}，请核对后继续索引"
    return ""


class Probe(BaseModel):
    provider: str = Field(
        pattern=r"^(?:openai|(?:profile|embedding):[1-9][0-9]{0,17})$"
    )
    revision: str


def active(store):
    from core.model_roles import selected

    if os.getenv("LINGER_RECALL") == "legacy":
        return None
    provider = selected(store, "embed")
    if (
        not provider.startswith("embedding:")
        and store.provider_kind(provider) != "openai"
    ):
        return None
    row = store.db.execute(
        "SELECT target FROM model_roles WHERE role='embed' AND provider=?", (provider,)
    ).fetchone()
    return (provider, row[0], store.vector_generation) if row else None


def parse(payload, count: int) -> list[array]:
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list) or len(items) != count:
        raise ValueError("向量数量不符")
    vectors = {}
    dimension = None
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("向量响应无效")
        i = item.get("index")
        v = item.get("embedding")
        if (
            not isinstance(i, int)
            or isinstance(i, bool)
            or i in vectors
            or not 0 <= i < count
            or not isinstance(v, list)
            or not 1 <= len(v) <= 16384
            or dimension not in (None, len(v))
            or not all(type(x) in (int, float) and math.isfinite(x) for x in v)
        ):
            raise ValueError("向量下标、维度或数值异常")
        dimension = len(v)
        norm = math.hypot(*v)
        if not norm or not math.isfinite(norm):
            raise ValueError("无效向量长度")
        vectors[i] = array("f", (x / norm for x in v))
    return [vectors[i] for i in range(count)]


async def request(store, provider: str, texts: list[str]) -> list[array]:
    config = service_profiles.config(store, provider, "embedding")
    base = config["base_url"].rstrip("/")
    url = base if base.endswith("/embeddings") else base + "/embeddings"
    headers = (
        {"Authorization": "Bearer " + config["secret"]} if config["secret"] else {}
    )
    body = dict(model=config["model"], input=texts)
    async with httpx.AsyncClient(
        timeout=12, trust_env=url.startswith("https:")
    ) as client:
        reservation = budget.Reservation(store, provider, {**body, "max_tokens": 0})
        response = await client.post(url, json=body, headers=headers)
        response.raise_for_status()
        payload = response.json()
        vectors = parse(payload, len(texts))
        reservation.settle(payload.get("usage"))
        return vectors


def save_pause(store, binding):
    # 只记录固定的原因类别。沿用当前索引版本，重启不自动重试已暂停的外部调用。
    store.db.execute(
        "INSERT OR REPLACE INTO recall_pause VALUES(1,?,?,?)",
        (binding[1], store.embedding_error, bool(store.embedding_block)),
    )


def restore_pause(store):
    row = store.db.execute(
        "SELECT error,blocked FROM recall_pause JOIN model_roles ON version=target WHERE role='embed'"
    ).fetchone()
    if row and active(store):
        store.embedding_error = row[0]
        store.embedding_block = row[0] if row[1] else ""


def status(store) -> dict:
    binding = active(store)
    total = store.db.execute("SELECT count(*) FROM recall_docs").fetchone()[0]
    if not binding:
        return dict(enabled=False, total=total)
    n, size = store.db.execute(
        "SELECT count(*),max(length(value)) FROM recall_service_vectors WHERE version=?",
        (binding[1],),
    ).fetchone()
    return dict(
        enabled=True,
        provider=binding[0],
        total=total,
        ready=n,
        dimension=(size or 0) // 4,
        error=store.embedding_error,
        query=store.embedding_block
        or store.rerank_warning
        or ("已有向量可查询" if n else "暂无向量，使用关键词"),
    )


async def fill(store, binding):
    provider, version, _ = binding
    cursor = 0
    while active(store) == binding and not store.embedding_block:
        rows = store.rows(
            """SELECT d.* FROM recall_docs d LEFT JOIN recall_service_vectors v ON v.doc=d.id
          WHERE d.id>? AND (v.doc IS NULL OR v.version!=? OR v.digest!=d.digest) ORDER BY d.id LIMIT 16""",
            cursor,
            version,
        )
        if not rows:
            break
        cursor = rows[-1]["id"]
        cache = {}
        docs = [
            (row, doc["text"][:550])
            for row in rows
            if (doc := index.resolve(store, row, cache))
        ]
        if not docs:
            await asyncio.sleep(0)
            continue
        vectors = await request(store, provider, [text for _, text in docs])
        if active(store) != binding:
            return
        size = store.db.execute(
            "SELECT length(value) FROM recall_service_vectors WHERE version=? LIMIT 1",
            (version,),
        ).fetchone()
        if size and size[0] != len(vectors[0]) * 4:
            raise DimensionChanged("模型维度变化")
        cache = {}
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            for (row, _), v in zip(docs, vectors, strict=True):
                if index.resolve(store, row, cache):
                    db.execute(
                        """INSERT OR REPLACE INTO recall_service_vectors
                    SELECT id,digest,?,? FROM recall_docs WHERE id=? AND digest=?""",
                        (version, v.tobytes(), row["id"], row["digest"]),
                    )
        await asyncio.sleep(0.1)


async def maintain(store):
    while True:
        binding = active(store)
        if binding and not store.embedding_error:
            try:
                await fill(store, binding)
                from runtime import success
                success()
            except (
                httpx.HTTPError,
                ValueError,
                OverflowError,
                OSError,
                sqlite3.Error,
            ) as exc:
                if active(store) == binding:
                    store.embedding_block = block_reason(exc) or store.embedding_block
                    store.embedding_error = (
                        store.embedding_block
                        or "本批索引失败，已暂停新增。可手动继续索引"
                    )
                    save_pause(store, binding)
        await asyncio.sleep(3)


async def nearest(store, binding, query):
    # 分页扫描，避免长时间占用主循环。跨页期间发生编辑时只接受原版本的命中。
    try:
        import numpy as np
    except ImportError:
        np = None
    best = []
    cursor = 0
    while True:
        rows = store.db.execute(
            "SELECT doc,digest,value FROM recall_service_vectors WHERE version=? AND doc>? ORDER BY doc LIMIT 256",
            (binding[1], cursor),
        ).fetchall()
        if not rows:
            break
        cursor = rows[-1][0]
        if any(len(row[2]) != len(query) * 4 for row in rows):
            raise DimensionChanged("查询向量维度变化")
        if np is not None:
            matrix = np.frombuffer(
                b"".join(r[2] for r in rows), dtype="float32"
            ).reshape(len(rows), len(query))
            scores = np.einsum("ij,j->i", matrix, np.asarray(query))
        else:
            scores = (
                sum(x * y for x, y in zip(query, memoryview(row[2]).cast("f")))
                for row in rows
            )
        for score, row in zip(scores, rows):
            if score >= 0.4:
                heapq.heappush(best, (float(score), row[0], row[1]))
                if len(best) > 40:
                    heapq.heappop(best)
        await asyncio.sleep(0)
        if store.vector_generation != binding[2]:
            return []
    cache = {}
    hits = []
    for _, ident, digest in sorted(best, reverse=True):
        row = store.db.execute(
            "SELECT * FROM recall_docs WHERE id=? AND digest=?", (ident, digest)
        ).fetchone()
        if row and (doc := index.resolve(store, row, cache)):
            hits.append(doc)
    return hits


async def search(store, binding, query, limit):
    from recall import search as keyword

    def fallback():
        return keyword(store, query, limit=limit, hybrid=False)

    if (
        store.embedding_block
        or not store.db.execute(
            "SELECT 1 FROM recall_service_vectors WHERE version=? LIMIT 1",
            (binding[1],),
        ).fetchone()
    ):
        return fallback()

    async def encode():
        if active(store) != binding:
            raise ValueError("已更换模型")
        return await request(store, binding[0], [query])

    try:
        (vector,) = await asyncio.wait_for(encode(), 7)
        if active(store) != binding:
            return fallback()
        matches = await nearest(store, binding, vector)
        if active(store) != binding:
            return fallback()
        hits = semantic.merge(
            keyword(store, query, limit=40, hybrid=False),
            matches,
            limit,
        )
        store.rerank_warning = ""
        return hits
    except (ValueError, httpx.HTTPError, OverflowError, asyncio.TimeoutError) as exc:
        if active(store) == binding:
            reason = block_reason(exc)
            if reason:
                store.embedding_block = store.embedding_error = reason
                save_pause(store, binding)
            store.rerank_warning = "向量查询不可用，已回退关键词"
        return fallback()


def restart_index(store, *, retry: bool):
    if not retry:
        store.db.execute("DELETE FROM recall_service_vectors")
    store.db.execute("DELETE FROM recall_pause")
    store.vector_generation += 1
    store.embedding_block = store.embedding_error = store.rerank_warning = ""
    store.audit(None, "向量索引", "继续" if retry else "重建")
    return status(store)


def routes(app, store):
    from core import model_roles, capabilities

    @app.post("/api/embedding/models")
    async def update(req: service_profiles.Profile):
        return dict(id=service_profiles.save(store, req, "embedding"))

    @app.post("/api/embedding/models/{ident}/delete")
    async def delete(ident: int):
        return service_profiles.delete(store, ident, "embedding")

    @app.get("/api/embedding/status")
    async def info():
        return status(store)

    @app.post("/api/embedding/probe")
    async def probe(req: Probe):
        if req.revision != model_roles.settings(store)["revision"]:
            raise HTTPException(409, "模型已变化，请刷新后测试")
        try:
            with capabilities.checking(store, req.provider, "embed") as check:
                vectors = await asyncio.wait_for(
                    request(store, req.provider, ["春天的花", "冬天的雪"]), 14
                )
                check["detail"] = f"{len(vectors[0])} 维"
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                502,
                f"向量服务返回 HTTP {exc.response.status_code}，请检查地址、密钥和模型名",
            ) from None
        except (ValueError, OverflowError, httpx.HTTPError, asyncio.TimeoutError):
            raise HTTPException(
                502, "向量测试失败，请核对连接、预算和响应格式"
            ) from None
        return dict(dimension=len(vectors[0]))

    @app.post("/api/embedding/rebuild")
    async def rebuild(req: Probe, retry: bool = False):
        binding = active(store)
        if (
            not binding
            or binding[0] != req.provider
            or req.revision != model_roles.settings(store)["revision"]
        ):
            raise HTTPException(409, "请先保存并核对向量模型")
        return restart_index(store, retry=retry)
