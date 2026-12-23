import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException

import maintenance
import recall
from core import model_roles as roles
from jobs import Jobs
from memory import embeddings, index, service_profiles
from storage import Store

KEY = "synthetic-embedding-value"


def assign(store, provider, consent=True):
    return roles.save(
        store,
        roles.Roles(
            main="session",
            mem="off",
            embed=provider,
            embed_consent=consent,
            revision=roles.settings(store)["revision"],
        ),
    )


def create(store, model="vec", ident=None):
    n = service_profiles.save(
        store,
        service_profiles.Profile(
            id=ident,
            name="向量",
            model=model,
            base_url="https://vec.example.org/v1",
            key=KEY,
        ),
        "embedding",
    )
    return f"embedding:{n}"


@pytest.mark.parametrize("shared", [False, True])
def test_incremental_and_semantic_recall(tmp_path, monkeypatch, shared):
    s = Store(tmp_path)
    if shared:
        s.configure_profile(
            "向量", "openai", "vec", KEY, "https://vec.example.org/v1/embeddings"
        )
        provider = "profile:1"
    else:
        provider = create(s)
    with pytest.raises(HTTPException) as exc:
        assign(s, provider, False)
    assert exc.value.status_code == 403 and not embeddings.active(s)
    assign(s, provider)
    calls = []

    def fake(req):
        assert str(req.url) == "https://vec.example.org/v1/embeddings"
        assert req.headers["authorization"] == "Bearer " + KEY
        body = json.loads(req.content)
        assert body["model"] == "vec"
        calls.append(body["input"])
        return httpx.Response(
            200,
            json=dict(
                data=[
                    dict(
                        index=i, embedding=[1, 0] if t in ("coffee", "咖啡") else [0, 1]
                    )
                    for i, t in reversed(list(enumerate(body["input"])))
                ],
                usage={"total_tokens": 5},
            ),
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(fake), **kw),
    )
    s.db.execute("INSERT INTO pi_sessions VALUES(2,'x','x')")
    s.add(2, "user", "项目保密")
    s.add(1, "assistant", "回答不索引")
    s.add(1, "user", "/回忆 hello")
    s.add(1, "user", "咖啡")
    s.add(1, "user", "茶")
    index.sync(s)

    async def check():
        binding = embeddings.active(s)
        await embeddings.fill(s, binding)
        await embeddings.fill(s, binding)
        assert calls == [["咖啡", "茶"]]
        assert embeddings.status(s)["dimension"] == 2
        assert not await recall.retrieve(s, "coffee", 8, local_only=True)
        hits = await recall.ranked_search(s, "coffee")
        assert [hit["text"] for hit in hits] == ["咖啡"]
        s.db.execute("INSERT INTO excluded VALUES(?)", (hits[0]["digest"],))
        assert embeddings.status(s)["ready"] == 1
        s.add(1, "user", "乙" * 700)
        index.sync(s)
        await embeddings.fill(s, binding)
        assert calls == [["咖啡", "茶"], ["coffee"], ["乙" * 550]]
        assert not await recall.ranked_search(s, "coffee")
        assign(s, "keyword")
        assert not s.rows("SELECT * FROM recall_service_vectors")

    asyncio.run(check())
    s.db.close()


def test_dimension_and_switch(tmp_path, monkeypatch):
    s = Store(tmp_path)
    one = create(s)
    two = create(s, "second")
    assign(s, one)
    s.add(1, "user", "first")
    index.sync(s)
    dim = 2

    async def fake(store, provider, texts):
        if dim == 4:
            assign(store, two)
        return embeddings.parse(
            dict(data=[dict(index=i, embedding=[1] * dim) for i in range(len(texts))]),
            len(texts),
        )

    monkeypatch.setattr(embeddings, "request", fake)
    asyncio.run(embeddings.fill(s, embeddings.active(s)))
    dim = 3
    s.add(1, "user", "second")
    index.sync(s)
    with pytest.raises(ValueError, match="维度"):
        asyncio.run(embeddings.fill(s, embeddings.active(s)))
    assert asyncio.run(recall.ranked_search(s, "first"))[0]["text"] == "first"
    assert "已回退" in recall.mode(s)
    assert s.embedding_block and "维度" in s.embedding_block
    embeddings.restart_index(s, retry=True)
    dim = 4
    asyncio.run(embeddings.fill(s, embeddings.active(s)))
    assert embeddings.status(s)["ready"] == 0
    create(s, "changed", 2)
    assert roles.selected(s, "embed") == "auto"
    assert not embeddings.active(s)
    s.db.close()


def test_bad_vectors():
    for v in ([], [0, 0], [1, float("nan")], [True], [None], [1] * 16385):
        with pytest.raises(ValueError):
            embeddings.parse({"data": [dict(index=0, embedding=v)]}, 1)
    for i in (0, False, -1, 2):
        with pytest.raises(ValueError):
            embeddings.parse(
                {"data": [dict(index=0, embedding=[1]), dict(index=i, embedding=[2])]},
                2,
            )


def test_restore_stops_remote_indexing(tmp_path):
    s = Store(tmp_path / "src")
    Jobs(s)
    assign(s, create(s))
    assert KEY not in str(service_profiles.profiles(s, "embedding"))
    blob = maintenance.export(s, "test-pass-embeddings")
    maintenance.restore(blob, "test-pass-embeddings", tmp_path / "dest")
    restored = Store(tmp_path / "dest")
    assert not embeddings.active(restored)
    assert not service_profiles.config(restored, "embedding:1", "embedding")["secret"]
    restored.db.close()
    s.db.close()


def test_multiple_pages_and_exclusion(tmp_path):
    s = Store(tmp_path)
    assign(s, create(s))
    for n in range(530):
        s.add(1, "user", f"item {n}")
    index.sync(s)
    binding = embeddings.active(s)
    vector = embeddings.parse({"data": [dict(index=0, embedding=[1, 0])]}, 1)[0]
    s.db.execute(
        "INSERT INTO recall_service_vectors SELECT id,digest,?,? FROM recall_docs",
        (binding[1], vector.tobytes()),
    )
    hits = asyncio.run(embeddings.nearest(s, binding, vector))
    assert len(hits) == 40 and hits[0]["text"] == "item 529"
    s.db.execute("INSERT INTO excluded VALUES(?)", (hits[0]["digest"],))
    assert hits[0] not in asyncio.run(embeddings.nearest(s, binding, vector))
    s.db.close()


@pytest.mark.parametrize("failure", ["batch", "auth", "budget"])
def test_partial_index_query(tmp_path, monkeypatch, failure):
    import budget

    s = Store(tmp_path)
    assign(s, create(s))
    s.add(1, "user", "咖啡")
    index.sync(s)
    calls = []

    async def request(store, provider, texts):
        calls.append(texts)
        if texts == ["缺失"]:
            if failure == "auth":
                raise httpx.HTTPStatusError(
                    "auth",
                    request=httpx.Request("POST", "https://example.org"),
                    response=httpx.Response(401),
                )
            if failure == "budget":
                raise budget.BudgetExceeded("不足")
            raise ValueError("bad batch")
        return embeddings.parse({"data": [dict(index=0, embedding=[1, 0])]}, 1)

    monkeypatch.setattr(embeddings, "request", request)

    async def check():
        await embeddings.fill(s, embeddings.active(s))
        s.add(1, "user", "缺失")
        index.sync(s)
        worker = asyncio.create_task(embeddings.maintain(s))
        await asyncio.sleep(0)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        info = embeddings.status(s)
        assert info["error"] and info["ready"] == 1 and info["total"] == 2
        hits = await recall.ranked_search(s, "coffee")
        assert [h["text"] for h in hits] == (["咖啡"] if failure == "batch" else [])
        assert (["coffee"] in calls) == (failure == "batch")
        assert (await recall.ranked_search(s, "缺失"))[0]["text"] == "缺失"

    asyncio.run(check())
    s.db.close()
