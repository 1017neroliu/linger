"""合成数据验证推荐的七天统计、跨日来源和反馈边界。"""

import asyncio
from datetime import date, timedelta
import json
import time

import pytest

import discovery
from memory import index
from recall import signature
from storage import Store, now
from test_stage3 import scenario


def day(age=0):
    return (date.today() - timedelta(days=age)).isoformat()


def card(store, interest, topic, age=0, quote=None):
    return store.db.execute(
        """INSERT INTO discovery_cards(day,topic,title,kind,interest,reason_quote,url,created,updated)
        VALUES(?,?,?,'dynamic',?,?,'https://example.org/article',?,?)""",
        (day(age), topic, topic + "资料", interest, quote or topic, day(age), day(age)),
    ).lastrowid


def message(store, text, age=0):
    mid = store.add(1, "user", text)
    store.db.execute("UPDATE message_time SET created=? WHERE id=?", (day(age), mid))
    return mid, signature(f"会话 1 · 消息 {mid}", text)


def candidate(store, mid, digest, state):
    store.db.execute(
        "INSERT INTO memory_candidates(mid,source,target,created,state) VALUES(?,?,'fixture',?,?)",
        (mid, digest, time.time(), state),
    )


def test_metrics_are_card_based_and_expire(tmp_path):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await post("discovery/config", enabled=True, provider="duckduckgo")
        assert (await get("discovery"))["quality"]["personal"]["adoption_rate"] is None
        await post("discovery/tags", tags=["风筝", "航海"])
        a = card(s, 1, "风筝")
        b = card(s, 2, "航海")
        card(s, 2, "航海")
        card(s, 0, "天气")
        card(s, 0, "过期", age=7)
        path = f"discovery/cards/{b}/"
        for _ in range(2):
            state = await post(path + "open")
        assert state["quality"]["news"]["published"] == 1
        assert state["quality"]["personal"]["opened"] == 1
        assert state["quality"]["personal"]["adopted"] == 0
        assert discovery.feedback_window(s)[1][2] == 0.15
        await post(path + "save")
        assert discovery.active_interests(s)[0]["id"] == 2
        assert discovery.feedback_window(s)[0]["personal"]["adoption_rate"] == 33.3
        await post(path + "save")
        assert discovery.feedback_window(s)[0]["personal"]["adopted"] == 0
        await post(path + "save")
        await post(path + "remind", due=time.time() + 600)
        q = discovery.feedback_window(s)[0]["personal"]
        assert q["adopted"] == q["reminded"] == q["saved"] == 1
        state = await post(path + "not_interested")
        q = state["quality"]["personal"]
        assert q["rejected"] == 1 and not q["ignored"] and not q["adopted"]
        assert q["rejection_rate"] == 33.3
        assert not any(t["id"] == 2 for t in discovery.active_interests(s))
        assert (await c.post(path + "save", json={})).status_code == 404
        await post("discovery/interests/2", action="resume")
        assert discovery.active_interests(s)[0]["id"] == 1
        await post(f"discovery/cards/{a}/ignore")
        assert discovery.feedback_window(s)[0]["personal"]["ignored"] == 1
        assert s.rows("SELECT DISTINCT score FROM discovery_interests") == [
            {"score": 0.6}
        ]
        state = await post("discovery/clear")
        assert all(not g["published"] for g in state["quality"].values())

    asyncio.run(scenario(tmp_path, check))


def test_bounded_feedback_decay_and_priority(tmp_path):
    s = Store(tmp_path)
    discovery.init(s)
    for ident, topic in enumerate(["花艺", "观星"], 1):
        proofs = []
        for age in range(ident):
            mid, _ = message(s, f"我想学{topic}", age)
            proofs.append(dict(mid=mid, sid=1, source="用户发言", quote=topic))
        s.db.execute(
            "INSERT INTO discovery_interests(topic,score,evidence,last_seen) VALUES(?,2,?,?)",
            (topic, json.dumps(proofs), day()),
        )
    card(s, 1, "花艺", age=3)
    s.db.execute("UPDATE discovery_cards SET saved=1")
    assert discovery.feedback_window(s)[1][1] == 0.5
    for _ in range(4):
        card(s, 1, "花艺")
    s.db.execute("UPDATE discovery_cards SET saved=1")
    assert discovery.feedback_window(s)[1][1] == 1.5
    assert discovery.active_interests(s)[0]["topic"] == "观星"
    s.db.execute("UPDATE discovery_cards SET day=?", (day(7),))
    assert not discovery.feedback_window(s)[1]
    s.db.close()


def test_late_confirmation_retries_and_replacement(tmp_path, monkeypatch):
    calls = []

    async def extract(store, provider, system, payload, name, schema):
        calls.append(payload["sources"])
        if len(calls) == 1:
            raise discovery.DiscoveryFailed("模拟超时")
        return {
            "items": [
                dict(
                    topic="地质勘探",
                    kind="domain",
                    confidence="high",
                    source_id=payload["sources"][0]["id"],
                    quote="地质勘探",
                )
            ]
        }

    monkeypatch.setattr(discovery, "ask_model", extract)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await post("discovery/config", enabled=True, provider="duckduckgo")
        mid, digest = message(s, "我想学地质勘探", 1)
        candidate(s, mid, digest, "候选")
        candidate(s, *message(s, "我想学摄影"), "已拒绝")
        candidate(s, *message(s, "我想学登山"), "待总结")
        assert await discovery.extract_interests(s, "ollama") == (0, 0)
        assert not calls
        await post(
            "facts",
            candidate=mid,
            source=digest,
            subject="我",
            attribute="目标",
            scope="学习",
            start=day(1),
        )
        with pytest.raises(discovery.DiscoveryFailed):
            await discovery.extract_interests(s, "ollama")
        assert await discovery.extract_interests(s, "ollama") == (1, 1)
        assert await discovery.extract_interests(s, "ollama") == (0, 0)
        assert len(calls) == 2 and calls[0] == calls[1]
        assert len(calls[0]) == 1 and "digest" not in calls[0][0]
        assert not discovery.active_interests(s)
        await post("discovery/interests/1", action="confirm")
        ident = card(s, 1, "地质勘探")
        assert (await get("discovery"))["cards"]
        _, new = message(s, "我的目标改为天文学")
        await post(
            "facts",
            source=new,
            subject="我",
            attribute="目标",
            scope="学习",
            start=day(),
            previous=1,
        )
        assert not discovery.active_interests(s)
        assert not (await get("discovery"))["cards"]
        for action in ["save", "open", "remind"]:
            response = await c.post(
                f"discovery/cards/{ident}/{action}", json={"due": time.time() + 300}
            )
            assert response.status_code == 404
        assert not s.rows("SELECT * FROM jobs")

    asyncio.run(scenario(tmp_path, check))


def test_summary_revocation_and_source_filter(tmp_path):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        mid, key = message(s, "我想学习天文摄影，另外有一条不相关的备注")
        candidate(s, mid, key, "已处理")
        index.sync(s)
        s.db.execute(
            "INSERT INTO memory_summaries(kind,topic,summary,refs,state,origin,stamp) VALUES('偏好','拍摄','我想学习天文摄影',?,'待确认','后台提取',?)",
            (json.dumps([key]), now()),
        )
        assert not discovery.recent_sources(s)[0] and not discovery.recent_sources(s)[1]
        await post("memory/summaries/1", version=1, action="accept")
        sources = discovery.recent_sources(s)
        assert not sources[0] and len(sources[1]) == 1
        source = sources[1][0]
        assert "备注" not in source["text"]
        ev = dict(source=source["source"], quote="天文摄影", seen=day())
        s.db.execute(
            "INSERT INTO discovery_interests(topic,score,evidence,last_seen) VALUES('天文摄影',2,?,?)",
            (json.dumps([ev]), day()),
        )
        assert discovery.active_interests(s)
        await post("memory/summaries/1", version=2, action="revoke")
        assert not discovery.active_interests(s) and not discovery.recent_sources(s)[1]

    asyncio.run(scenario(tmp_path, check))


def test_cross_day_weak_mentions_recheck(tmp_path, monkeypatch):
    async def extract(store, provider, system, payload, name, schema):
        return {
            "items": [
                dict(topic="陶瓷", source_id=source["id"], quote="陶瓷", kind="domain")
                for source in payload["sources"]
            ]
        }

    monkeypatch.setattr(discovery, "ask_model", extract)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        first, _ = message(s, "陶瓷纹样", 2)
        await discovery.extract_interests(s, "ollama")
        assert "陶瓷" not in discovery.state_get(s, "mentions")
        assert not (await get("discovery"))["interests"]
        message(s, "陶瓷工艺", 1)
        await discovery.extract_interests(s, "ollama")
        await post("discovery/interests/1", action="confirm")
        assert discovery.active_interests(s)[0]["days"] == 2
        s.db.execute(
            "UPDATE messages SET content='已更正的陶瓷话题' WHERE id=?", (first,)
        )
        assert discovery.active_interests(s)[0]["days"] == 1

    asyncio.run(scenario(tmp_path, check))


def test_revoke_during_search_stops_card_model(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await post("discovery/config", enabled=True, provider="duckduckgo")
        mid, key = message(s, "我想学木刻")
        proof = dict(mid=mid, sid=1, source="发言", quote="木刻")
        s.db.execute(
            "INSERT INTO discovery_interests(topic,kind,score,evidence,last_seen) VALUES('木刻','domain',2,?,?)",
            (json.dumps([proof]), day()),
        )
        seen = []

        async def search(store, provider, query, limit):
            seen.append(query)
            store.db.execute("INSERT INTO excluded VALUES(?)", (key,))
            return [dict(title="木刻工艺", url="https://example.org/wood")]

        async def unexpected(*args, **kwargs):
            pytest.fail("检索期间已排除来源，不应继续发给生成模型")

        monkeypatch.setattr(discovery, "search_web", search)
        monkeypatch.setattr(discovery, "ask_model", unexpected)
        result = await discovery.build_cards(
            s, discovery.config(s), "ollama", dict(attempted=0)
        )
        assert len(seen) == 1 and result["generated"] == 0
        assert not discovery.active_interests(s)

    asyncio.run(scenario(tmp_path, check))


def test_weak_reference_expired_or_excluded(tmp_path, monkeypatch):
    async def extract(store, provider, system, payload, name, schema):
        return {
            "items": [
                dict(topic="版画", quote="版画", source_id=source["id"])
                for source in payload["sources"]
            ]
        }

    monkeypatch.setattr(discovery, "ask_model", extract)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        first, key = message(s, "版画材料")
        await discovery.extract_interests(s, "ollama")
        s.db.execute("INSERT INTO excluded VALUES(?)", (key,))
        second, _ = message(s, "版画历史")
        await discovery.extract_interests(s, "ollama")
        assert not (await get("discovery"))["interests"]
        s.db.execute("UPDATE message_time SET created=? WHERE id=?", (day(7), second))
        prior = json.loads(discovery.state_get(s, "mentions"))
        for row in prior.values():
            row["seen"] = day(7)
        discovery.state_set(s, "mentions", json.dumps(prior))
        message(s, "版画工具")
        await discovery.extract_interests(s, "ollama")
        assert not (await get("discovery"))["interests"]

    asyncio.run(scenario(tmp_path, check))
