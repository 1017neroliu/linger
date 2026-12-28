import asyncio
import json
import time
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import assistant_feed
import discovery
from core import proactive
from memory import turn_topics
from storage import Store
from test_stage3 import scenario


def local(tmp_path):
    store = Store(tmp_path)
    discovery.init(store)
    store.db.execute("INSERT INTO sessions VALUES(1,'本机测试')")
    return store


def add(store, text, stamp):
    mid = store.add(1, "user", text)
    store.db.execute(
        "UPDATE message_time SET created=? WHERE id=?",
        (datetime.fromtimestamp(stamp).astimezone().isoformat(), mid),
    )
    return mid


def test_aggregate_candidates_and_forget(tmp_path):
    s = local(tmp_path)
    now = time.time()
    one = add(s, "表弟最近在找工作", now - 1200)
    two = add(s, "表弟正在求职", now - 1100)
    for text in [
        "比如表弟找工作",
        "我需要你帮我写个脚本",
        "我不喜欢骑车",
        "别记我喜欢滑雪",
        "我想学摄影，密码是1234567",
        "/记住 我喜欢阅读",
    ]:
        add(s, text, now - 1000)
    s.add(1, "assistant", "我喜欢摄影")
    turn_topics.ingest(s, now)
    assert turn_topics.ingest(s, now) == (0, False)
    (group,) = turn_topics.aggregate(s, now)
    assert group["mids"] == [two, one] and group["weight"] > 3
    assert {c["kind"] for c in json.loads(group["choices"])} == {
        "跟进问询",
        "沟通话术",
        "下一步",
    }
    (pick,) = proactive.rank(s, now)
    assert "表弟" in pick["text"] and pick["kind"] == "沟通话术"
    s.db.execute("INSERT INTO excluded VALUES(?)", (group["source"],))
    s.db.execute("UPDATE messages SET role='notice' WHERE id=?", (one,))
    assert not proactive.rank(s, now) and not s.rows("SELECT * FROM turn_topics")
    s.db.close()


def test_manual_lifetime_and_auto_priority(tmp_path):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        state = await post("discovery/tags", tags=["木工", "陶艺", "观鸟"])
        assert all(
            it["score"] == 0.6 and it["mentions"] == 0 for it in state["interests"]
        )
        mid = s.add(1, "user", "我喜欢摄影")
        stamp = date.today().isoformat()
        proof = dict(mid=mid, sid=1, quote="摄影", source="对话")
        s.db.execute(
            """INSERT INTO discovery_interests(topic,kind,score,mentions,evidence,created,updated,last_seen)
                    VALUES('摄影','domain',2,1,?,?,?,?)""",
            (json.dumps([proof]), stamp, stamp, stamp),
        )
        auto, supplement = discovery.active_interests(s)
        assert auto["topic"] == "摄影" and not auto["manual"] and supplement["manual"]
        await post("discovery/tags", tags=["摄影"])
        s.db.execute(
            "UPDATE discovery_interests SET evidence=json_set(evidence,'$[#-1].expires',?)",
            (stamp,),
        )
        (auto,) = discovery.active_interests(s)
        assert auto["topic"] == "摄影" and auto["score"] == 2 and not auto["manual"]
        await post("discovery/tags", tags=["陶艺"])
        assert discovery.active_interests(s)[1]["topic"] == "陶艺"
        old = dict(
            evidence='[{"manual":true}]',
            created=(date.today() - timedelta(days=30)).isoformat(),
            score=3,
        )
        assert not discovery.effective_score(old)

    asyncio.run(scenario(tmp_path, check))


def test_local_news_threshold_and_control(tmp_path):
    s = local(tmp_path)
    now = time.time()
    add(s, "聊聊摄影", now - 300)
    s.db.execute("UPDATE discovery_config SET enabled=1")
    s.db.execute(
        """INSERT INTO discovery_cards(day,kind,title,interest,url) VALUES(?,'dynamic', '摄影大赛开幕',0,'https://example.org/news')""",
        (date.today().isoformat(),),
    )
    turn_topics.ingest(s, now)
    assert not proactive.rank(s, now)
    mid = add(s, "我喜欢摄影", now - 30)
    turn_topics.ingest(s, now)
    (row,) = proactive.rank(s, now)
    assert row["mids"][0] == mid and row["kind"] == "相关新闻"
    discovery.state_set(s, "content_mode", "news")
    assert not proactive.rank(s, now)
    discovery.state_set(s, "content_mode", "mixed")
    s.db.execute(
        "INSERT INTO discovery_muted VALUES(?,?,?)", ("摄影", now + 3600, "用户删除")
    )
    assert not proactive.rank(s, now)
    s.db.close()


def test_date_is_bound_to_message(tmp_path):
    s = local(tmp_path)
    now = datetime.now().replace(hour=12).timestamp()
    add(s, "我明天要和客户沟通方案", now)
    turn_topics.ingest(s, now)
    assert not proactive.rank(s, now + 3600)
    (row,) = proactive.rank(s, now + 86400)
    assert row["kind"] == "跟进提醒" and row["score"] == 0.96
    assert not proactive.rank(s, now + 2 * 86400)
    s.db.close()


def test_event_digest_and_audit(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        app = c._transport.app
        s = app.state.discovery.store
        s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
        stamp = time.time()
        monkeypatch.setattr(assistant_feed, "time", SimpleNamespace(time=lambda: stamp))
        await post("rhythm", start=0, end=0, cap=0)
        for text in ("表弟正在找工作", "我准备参加面试", "我打算整理资料"):
            add(s, text, stamp - 1800)
        app.state.turn_finished.set()
        for _ in range(100):
            if app.state.proactive_ready:
                break
            await asyncio.sleep(0.05)
        assert app.state.proactive_ready, s.rows("SELECT * FROM audit")
        assert await post("digest") is None
        await post("rhythm", start=0, end=0, cap=1)
        results = await asyncio.gather(post("digest"), post("digest"))
        assert results.count(None) == 1
        assert "表弟" in next(r for r in results if r)["content"]
        logs = [
            json.loads(r["result"])
            for r in s.rows("SELECT result FROM audit WHERE action='主动推送'")
        ]
        print(logs)
        assert len(logs) == len(await get("activity")) == 2
        assert all(
            r["reason"]
            and r["mids"]
            and r["sid"] == 1
            and r["score"] >= proactive.THRESHOLD
            for r in logs
        )
        assert all(r["trigger"] == "对话结束" for r in logs)
        app.state.proactive_ready = "定时检查"
        assert await post("digest") is None
        await post("rhythm", start=0, end=0, cap=2)
        assert await post("digest") is None
        stamp += 301
        assert "整理资料" in (await post("digest"))["content"]
        assert not proactive.rank(s, stamp)
        await post("discovery/clear")
        assert not s.rows("SELECT * FROM turn_topics")

    asyncio.run(scenario(tmp_path, check))


def test_real_chat_prepares_locally_and_can_be_corrected(tmp_path):
    async def check(c, get, post, wait):
        app = c._transport.app
        s = app.state.discovery.store
        response = await c.post(
            "chat", json=dict(provider="offline", text="表弟找工作")
        )
        response.raise_for_status()
        for _ in range(80):
            topics = await get("discovery/local-topics")
            if topics:
                break
            await asyncio.sleep(0.05)
        assert topics, response.text
        (topic,) = topics
        assert topic["topic"] == "表弟找工作" and len(topic["choices"]) == 3
        assert not (await get("discovery"))["interests"]
        assert not await post(
            f"discovery/local-topics/{topic['mid']}/dismiss", topic=topic["topic"]
        )
        assert s.rows("SELECT 1 FROM messages WHERE id=?", topic["mid"])
        assert not proactive.rank(s, time.time() + 1200)

    asyncio.run(scenario(tmp_path, check))


def test_retraction_and_source_pause(tmp_path):
    s = local(tmp_path)
    now = time.time()
    add(s, "我在关注摄影的最新进展", now - 3600)
    add(s, "表弟最近在找工作", now - 3600)
    turn_topics.ingest(s, now)
    assert len(turn_topics.aggregate(s, now)) == 2
    s.db.execute("INSERT INTO session_flags VALUES(1,0,1)")
    assert not proactive.rank(s, now)
    s.db.execute("DELETE FROM session_flags")
    add(s, "我不再关注摄影了", now - 90)
    add(s, "表弟已经找到工作了", now - 30)
    turn_topics.ingest(s, now)
    assert not turn_topics.aggregate(s, now)
    s.db.close()


def test_restart_due_reminder_and_quiet_hours(tmp_path):
    s = local(tmp_path)
    stamp = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    mid = add(s, "我明天要提交报告", (stamp - timedelta(days=1)).timestamp())
    s.db.close()

    async def check(c, get, post, wait):
        app = c._transport.app
        s = app.state.discovery.store
        await post("rhythm", start=0, end=0, cap=2)
        for _ in range(40):
            if app.state.proactive_ready:
                break
            await asyncio.sleep(0.05)
        assert app.state.proactive_ready == "启动回补"
        hour = datetime.now().hour
        await post("rhythm", start=hour, end=(hour + 1) % 24, cap=2)
        assert await post("digest") is None and not await get("activity")
        await post("rhythm", start=0, end=0, cap=2)
        assert "提交报告" in (await post("digest"))["content"]
        log = json.loads(
            s.rows("SELECT result FROM audit WHERE action='主动推送'")[0]["result"]
        )
        assert log["kind"] == "跟进提醒" and log["mids"] == [mid]

    asyncio.run(scenario(tmp_path, check))
