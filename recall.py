import hashlib
import math
import os
import re
from collections import Counter
from datetime import datetime


def terms(text):
    for word in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.lower()):
        if word.isascii():
            yield word
        else:
            yield from word
            yield from (word[i : i + 2] for i in range(len(word) - 1))


def vector(tokens):
    # 本地字符 n-gram 稀疏向量，避免把记忆发往外部嵌入服务。
    counts = Counter(tokens)
    norm = math.sqrt(sum(v * v for v in counts.values())) or 1
    return {k: v / norm for k, v in counts.items()}


def sources(store):
    from studio import expired

    for path in store.memory.glob("*.md"):
        if path.is_symlink() or not path.is_file():
            continue
        if not re.fullmatch(r"(USER|MEMORY|\d{4}-\d{2}-\d{2})\.md", path.name):
            continue
        for i, line in enumerate(path.read_text(encoding="utf8").splitlines(), 1):
            if line.strip() and not line.startswith("[已过期]") and not expired(line):
                yield (
                    f"{path.name}:{i}",
                    store.clean(line),
                    datetime.fromtimestamp(path.stat().st_mtime).isoformat(
                        timespec="minutes"
                    ),
                )
    for m in store.rows(
        "SELECT id,sid,content,created FROM messages LEFT JOIN message_time USING(id) WHERE role='user' AND content NOT LIKE '/%' AND NOT EXISTS(SELECT 1 FROM pi_sessions p WHERE p.sid=messages.sid) AND NOT EXISTS(SELECT 1 FROM peers p WHERE p.sid=messages.sid) ORDER BY id DESC"
    ):
        yield (
            f"会话 {m['sid']} · 消息 {m['id']}",
            store.clean(m["content"]),
            m["created"] or "早期消息",
        )


def signature(source, text):
    return hashlib.sha256((source + "\n" + text).encode()).hexdigest()


def text_match(query, text):
    # 短词要求完整匹配。长中文查询至少覆盖六成相邻词组，不能凭一个常见字召回。
    words = re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", query.casefold())
    body = text.casefold()
    identifiers = [word for word in words if word.isascii()]
    if identifiers:
        # 空格分隔的关键词保持并集，连字符标识符要求整体命中。
        if re.fullmatch(r"[a-z0-9_]+(?:-[a-z0-9_]+)+", query.strip(), re.I):
            return query.strip().casefold() in body
        return any(
            re.search(r"(?<![a-z0-9_])" + re.escape(word) + r"(?![a-z0-9_])", body)
            for word in identifiers
        )
    groups = {w for w in words if len(w) == 1}
    groups.update(word[i : i + 2] for word in words for i in range(len(word) - 1))
    return bool(groups) and sum(g in body for g in groups) >= math.ceil(
        len(groups) * 0.6
    )


def legacy_search(store, query):
    tokens = list(terms(query))[:64]
    if not tokens:
        return []
    q = vector(tokens)
    # 每次从当前源构建临时索引，删除、纠正无需同步持久化副本。
    db = store.db
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.lookup USING fts5(words)")
    db.execute("DELETE FROM temp.lookup")
    docs = {}
    hidden = {r["digest"] for r in store.rows("SELECT digest FROM excluded")}
    for source, text, date in sources(store):
        key = signature(source, text)
        if key in hidden or signature(source.split(":")[0], text) in hidden:
            continue
        words = list(terms(text))
        idx = db.execute(
            "INSERT INTO temp.lookup(words) VALUES(?)", (" ".join(words),)
        ).lastrowid
        docs[idx] = dict(source=source, text=text, date=date, digest=key)
    hits = []
    for idx, rank in db.execute(
        "SELECT rowid,bm25(lookup) FROM temp.lookup WHERE lookup MATCH ? ORDER BY rank LIMIT 80",
        (" OR ".join(f'"{w}"' for w in q),),
    ):
        doc = docs[idx]
        if not text_match(query, doc["text"]):
            continue
        v = vector(terms(doc["text"]))
        score = sum(n * v.get(w, 0) for w, n in q.items()) - rank / (1 - rank)
        hits.append((score, doc))
    db.execute("DELETE FROM temp.lookup")
    return [d for _, d in sorted(hits, key=lambda x: -x[0])[:8]]


def search(store, query, *, limit=8, hybrid=True):
    from memory.index import candidates

    from memory import personal
    if personal.personal_search(query):
        return personal.search_hits(store, query, limit)
    if os.getenv("LINGER_RECALL") == "legacy":
        return legacy_search(store, query)
    q = vector(list(terms(query))[:64])
    if not q:
        return []
    hits = []
    for doc, rank in candidates(store, q):
        if not text_match(query, doc["text"]):
            continue
        v = vector(terms(doc["text"]))
        score = sum(n * v.get(w, 0) for w, n in q.items()) - rank / (1 - rank)
        hits.append((score, doc))
    keyword = [doc for _, doc in sorted(hits, key=lambda x: -x[0])[:40]]
    if hybrid and store.encoder:
        from memory import semantic

        try:
            return semantic.merge(
                keyword, semantic.nearest(store, query, store.encoder), limit
            )
        except Exception:
            store.encoder = None
            store.embedding_status = "本机语义查询失败，已退回关键词检索"
    return keyword[:limit]


def health(store):
    from memory import embeddings
    from core.model_roles import selected

    state = embeddings.status(store)
    provider = selected(store, "embed")
    total = state["total"]
    ready = state.get("ready")
    if provider == "auto" and store.encoder is not None:
        ready = store.db.execute(
            "SELECT count(*) FROM recall_embeddings WHERE version=?",
            (store.encoder.version,),
        ).fetchone()[0]
    pending = store.db.execute("SELECT count(*) FROM recall_queue").fetchone()[0]
    warning = getattr(store, "index_warning", "")
    reason = state.get("error") or store.embedding_block or store.rerank_warning or ""
    rank_warning = (
        store.rerank_status
        if selected(store, "rerank") != "off" and "不可用" in store.rerank_status
        else ""
    )
    if provider == "auto" and (
        "失败" in store.embedding_status or "不可用" in store.embedding_status
    ):
        reason = store.embedding_status
    degraded = bool(
        store.embedding_block
        or store.rerank_warning
        or (state["enabled"] and not ready)
        or (provider == "auto" and reason)
    )
    counts = f"文字索引 {total} 条" + (
        f" · 语义索引 {ready}/{total} 条" if ready is not None else ""
    )
    if pending:
        counts += f" · 待更新 {pending} 条"
    label = (
        "语义索引暂停"
        if state.get("error")
        else "检索降级"
        if reason or warning or rank_warning
        else ""
    )
    if state["enabled"] and not ready and total and not label:
        label = "语义索引构建中"
    if degraded and label:
        label += "，已降级为文字匹配"
    elif state.get("error") and ready:
        label += "，仅部分语义索引可用"
    alert = (
        " · ".join(v for v in (label, warning, reason, rank_warning, counts) if v)
        if label
        else ""
    )
    empty = (
        "当前文字匹配无结果，语义检索不可用，不能据此判断是否记过。"
        if degraded
        else "已检索范围内没有匹配的记忆。"
    )
    if state.get("error"):
        empty = "语义索引暂停。" + empty
    if warning or pending or (ready is not None and ready < total and not degraded):
        empty += " 索引尚未全部更新。"
    return dict(
        total=total,
        ready=ready,
        pending=pending,
        degraded=bool(degraded or warning or rank_warning),
        alert=alert,
        empty=empty,
        mode=alert or counts + " · " + mode(store),
    )


def mode(store) -> str:
    from core.model_roles import selected

    base = retrieval_mode(store)
    if selected(store, "rerank") == "off" or os.getenv("LINGER_RECALL") == "legacy":
        return base
    return base + " · " + (store.rerank_status or "已启用 Rerank")


def retrieval_mode(store) -> str:
    from core.model_roles import selected

    provider = selected(store, "embed")
    if os.getenv("LINGER_RECALL") == "legacy" or provider == "keyword":
        return "本机关键词检索"
    if provider == "auto":
        return store.embedding_status
    from memory import embeddings

    state = embeddings.status(store)
    if state["enabled"]:
        parts = [
            f"Embedding 已索引 {state['ready']}/{state['total']} 条 · {state['dimension']} 维"
        ]
        if state["error"]:
            parts.append(state["error"])
        parts.append("已回退关键词" if store.embedding_block else state["query"])
        return " · ".join(parts)
    return (
        store.rerank_warning
        or "关键词检索 · Ollama 向量重排 · " + store.model_config(provider)["model"]
    )


def cosine_order(rows, vectors, limit=8):
    if not isinstance(vectors, list) or len(vectors) != len(rows) + 1:
        raise ValueError("向量数量不符")

    def unit(v):
        if (
            not isinstance(v, list)
            or not 1 <= len(v) <= 16384
            or not all(type(x) in (int, float) and math.isfinite(x) for x in v)
        ):
            raise ValueError("向量格式不可用")
        norm = math.hypot(*v)
        if not norm or not math.isfinite(norm):
            raise ValueError("向量长度不可用")
        return [x / norm for x in v]

    q = unit(vectors[0])
    scores = [sum(a * b for a, b in zip(q, unit(v), strict=True)) for v in vectors[1:]]
    return [
        rows[i]
        for i in sorted(range(len(rows)), key=scores.__getitem__, reverse=True)[:limit]
    ]


async def retrieve(store, query: str, limit: int, *, local_only=False) -> list[dict]:
    """按配置召回。项目交接预览不发送查询到外部向量服务。"""
    import asyncio
    import httpx
    import budget
    from core.model_roles import selected, target
    from memory import index

    from memory import personal
    if personal.personal_search(query):
        return personal.search_hits(store, query, limit)
    provider = selected(store, "embed")
    if provider == "auto" or os.getenv("LINGER_RECALL") == "legacy":
        return search(store, query, limit=limit)
    from memory import embeddings

    binding = embeddings.active(store)
    if binding:
        if local_only:
            return search(store, query, limit=limit, hybrid=False)
        return await embeddings.search(store, binding, query, limit)
    rows = search(store, query, limit=max(16, limit), hybrid=False)
    if provider == "keyword" or len(rows) < 2:
        return rows[:limit]
    binding = target(store, provider)
    body = dict(
        model=store.model_config(provider)["model"],
        input=[query] + [row["text"][:550] for row in rows],
    )

    async def embed():
        if selected(store, "embed") != provider or target(store, provider) != binding:
            raise ValueError("重排模型已变化")
        async with httpx.AsyncClient(timeout=6, trust_env=False) as client:
            reservation = budget.Reservation(store, provider, {**body, "max_tokens": 0})
            response = await client.post("http://127.0.0.1:11434/api/embed", json=body)
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("无效向量响应")
            reservation.settle(dict(total_tokens=result.get("prompt_eval_count")))
            return cosine_order(rows, result.get("embeddings"), limit)

    try:
        hits = await asyncio.wait_for(embed(), 7)
        store.rerank_warning = ""
    except (
        asyncio.TimeoutError,
        httpx.HTTPError,
        ValueError,
        OverflowError,
        TypeError,
    ):
        store.rerank_warning = "向量重排不可用或预算不足，已使用关键词检索"
        hits = rows[:limit]
    if selected(store, "embed") != provider or target(store, provider) != binding:
        return search(store, query, hybrid=False)
    try:
        index.evidence(store, [r["digest"] for r in hits])
    except ValueError:
        return search(store, query, hybrid=False)
    return hits


async def ranked_search(store, query: str) -> list[dict]:
    """独立精排在召回之后执行，关闭时保留现有检索行为。"""
    import asyncio
    import httpx
    from core.model_roles import selected
    from memory import index, rerank

    from memory import personal
    if personal.personal_search(query):
        return personal.search_hits(store, query, 8)
    provider = selected(store, "rerank")
    if provider == "off" or os.getenv("LINGER_RECALL") == "legacy":
        return await retrieve(store, query, 8)

    def current():
        return store.db.execute(
            "SELECT target FROM model_roles WHERE role='rerank'"
        ).fetchone()

    binding = current()[0]
    rows = await retrieve(store, query, 30)
    if len(rows) < 2:
        store.rerank_status = "候选不足两条，未请求 Rerank"
        return rows

    def unchanged():
        return selected(store, "rerank") == provider and current()[0] == binding

    async def rank():
        if not unchanged():
            raise ValueError("重排设置已变化")
        docs = index.evidence(store, [r["digest"] for r in rows])
        return await rerank.request(store, provider, query, [d["内容"] for d in docs])

    try:
        order = await asyncio.wait_for(rank(), 7)
        ranked = [rows[i] for i in order]
        status = f"Rerank 精排 · {len(rows)} 条候选，返回 {len(ranked)} 条"
    except (
        ValueError,
        httpx.HTTPError,
        asyncio.TimeoutError,
        OverflowError,
        TypeError,
    ):
        ranked = rows[:8]
        status = "Rerank 不可用或预算不足，已保留召回排序"
    if not unchanged():
        return search(store, query, hybrid=False)
    store.rerank_status = status
    try:
        index.evidence(store, [r["digest"] for r in ranked])
    except ValueError:
        store.rerank_status = "来源已变化，已重新检索"
        return search(store, query, hybrid=False)
    return ranked
