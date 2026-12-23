import asyncio
import json

import httpx
import pytest

import recall
from core import model_roles as roles
from memory import rerank
from storage import Store
from test_stage3 import scenario


KEY = "test-private-rank-secret"
MODEL = dict(
    name="文档精排",
    model="bge-reranker-v2-m3",
    base_url="https://rank.example.org/v1",
    key=KEY,
)


def bind(s, provider="rerank:1"):
    return roles.save(
        s,
        roles.Roles(
            main="session",
            mem="off",
            embed="keyword",
            rerank=provider,
            rerank_consent=True,
            revision=roles.settings(s)["revision"],
        ),
    )


def test_profile_consent_and_probe(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        s = Store(tmp_path)
        result = await post("rerank/models", **MODEL)
        assert result == {"id": 1}
        home = await get("home")
        assert KEY not in str(home) and home["rerank_profiles"][0]["has_key"]
        assert KEY not in s.rows("SELECT secret FROM rerank_profiles")[0]["secret"]
        assert not home["profiles"]
        rev = home["model_roles"]["revision"]
        fields = dict(
            main="session", mem="off", embed="auto", revision=rev, rerank="rerank:1"
        )
        assert (await c.post("model-roles", json=fields)).status_code == 403
        config = await post("model-roles", **fields, rerank_consent=True)
        assert config["rerank"] == "rerank:1"
        assert roles.selected(s, "rerank") == "rerank:1"
        for url in (
            "https://other.example.org",
            "http://remote.example.org/v1",
            "https://example.com/v1?secret=yes",
        ):
            assert (
                await c.post(
                    "rerank/models",
                    json={**MODEL, "id": 1, "key": None, "base_url": url},
                )
            ).status_code == 400
        sent = []

        async def fake(store, provider, query, documents):
            sent.append((provider, query, documents))
            return [0, 1]

        monkeypatch.setattr(rerank, "request", fake)
        await post("rerank/probe", provider="rerank:1", revision=config["revision"])
        assert sent == [
            (
                "rerank:1",
                "哪种水果是黄色的？",
                ["香蕉成熟后通常为黄色。", "天空是蓝色的。"],
            )
        ]
        await post(
            "rerank/models", **{**MODEL, "id": 1, "model": "new-name", "key": None}
        )
        assert roles.selected(s, "rerank") == "off"
        assert (await get("home"))["model_roles"]["invalid"] == ["rerank"]
        assert rerank.config(s, "rerank:1")["secret"] == KEY
        await post("rerank/models/1/delete")
        assert not (await get("home"))["rerank_profiles"]
        s.db.close()

    asyncio.run(scenario(tmp_path, check))


@pytest.mark.parametrize("shared", [True, False])
def test_top30_rerank_and_revalidate(tmp_path, monkeypatch, shared):
    s = Store(tmp_path)
    for i in range(34):
        s.add(1, "user", f"文档资料 {i} " + ("甲" * 600))
    s.add(1, "user", "文档资料 excluded")
    hidden = recall.search(s, "excluded")[0]
    s.db.execute("INSERT INTO excluded VALUES(?)", (hidden["digest"],))
    if shared:
        s.configure_profile(
            "已有档案",
            "openai",
            "bge-reranker-v2-m3",
            KEY,
            "https://rank.example.org/v1/rerank",
        )
        provider = "profile:1"
    else:
        rerank.save(s, rerank.Profile(**MODEL))
        provider = "rerank:1"
    rows = recall.search(s, "文档资料", limit=30)
    assert len(rows) == 30
    assert asyncio.run(recall.ranked_search(s, "文档资料")) == rows[:8]
    bind(s, provider)
    attempts = []

    def fake(request):
        assert str(request.url) == "https://rank.example.org/v1/rerank"
        assert request.headers["Authorization"] == "Bearer " + KEY
        assert json.loads(request.content) == dict(
            model=MODEL["model"],
            query="文档资料",
            documents=[r["text"][:550] for r in rows],
            top_n=5,
        )
        attempts.append(1)
        if len(attempts) == 2:
            return httpx.Response(503)
        if len(attempts) == 3:
            s.db.execute("INSERT INTO excluded VALUES(?)", (rows[29]["digest"],))
        return httpx.Response(
            200,
            json=dict(
                results=[
                    dict(index=i, relevance_score=i, document="非原文")
                    for i in range(25, 30)
                ],
                usage=dict(total_tokens=32),
            ),
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(fake), **kw),
    )
    assert asyncio.run(recall.ranked_search(s, "文档资料")) == rows[::-1][:5]
    assert "Rerank 精排" in recall.mode(s)
    assert s.rows("SELECT tokens FROM usage")[0]["tokens"] == 32
    assert asyncio.run(recall.ranked_search(s, "文档资料")) == rows[:8]
    assert "已保留" in recall.mode(s)
    assert rows[29] not in asyncio.run(recall.ranked_search(s, "文档资料"))
    assert "来源已变化" in recall.mode(s)
    s.db.execute("UPDATE limits_config SET daily=1")
    assert len(asyncio.run(recall.ranked_search(s, "文档资料"))) == 8
    assert len(attempts) == 3
    s.db.close()


def test_protocol():
    assert rerank.order(
        {"data": [{"index": 0, "score": 0.2}, {"index": 1, "score": 0.9}]}, 2, 2
    ) == [1, 0]
    for items in [
        [],
        [{"index": 0, "score": 1}] * 2,
        [{"index": 2, "score": 1}],
        [{"index": 0, "score": float("nan")}],
        [{"index": False, "score": 1}],
    ]:
        with pytest.raises(ValueError):
            rerank.order({"results": items}, 2, 1)


def test_backup_requires_new_consent(tmp_path):
    import maintenance
    from jobs import Jobs

    s = Store(tmp_path / "src")
    Jobs(s)
    rerank.save(s, rerank.Profile(**MODEL))
    bind(s)
    password = "synthetic-rerank-test"
    for include in (True, False):
        blob = maintenance.export(s, password, include)
        path = tmp_path / str(include)
        maintenance.restore(blob, password, path)
        restored = Store(path)
        assert roles.selected(restored, "rerank") == "off"
        assert rerank.config(restored, "rerank:1")["secret"] == (KEY if include else "")
        restored.db.close()
    s.db.close()
