"""联网推荐按报道日期排，同日保留相关性与活动优先级。"""

import asyncio
from datetime import date, datetime, timedelta

from test_stage3 import scenario

import discovery
import news_agent
from storage import Store


def day(age=0):
    return (date.today() - timedelta(days=age)).isoformat()


def article(name, score, age):
    row = dict(title=name, published=day(age), url=f"https://example.org/{age}/{score}")
    result = news_agent.public_article("中新网", "公开资讯", score, row, "摘要", "来源")
    result["fingerprint"] = discovery.fingerprint(result)
    return result


def test_recent_news_before_old_scores(tmp_path):
    store = Store(tmp_path)
    discovery.init(store)
    store.db.execute("UPDATE discovery_config SET enabled=1,provider='auto'")
    discovery.state_set(store, "content_mode", "news")
    for name, score, age in [
        ("超期报道", 103, 7),
        ("本周报道", 102, 6),
        ("昨天科技甲", 90, 1),
        ("昨天科技乙", 85, 1),
        ("实时热搜", 88, 0),
        ("开票活动", 40, 12),
        ("昨日热榜", 104, 1),
    ]:
        trend = name in ("实时热搜", "昨日热榜")
        store.db.execute(
            """INSERT INTO discovery_cards(day,topic,title,kind,interest,reason_quote,url,score,published,ticket_date)
            VALUES(?,?,?,'dynamic',0,'','https://example.org/',?,?,?)""",
            (
                day(age) if trend else day(),
                "实时热搜" if trend else name,
                name,
                score,
                "" if trend else day(age),
                day() if name == "开票活动" else "",
            ),
        )
    store.db.execute(
        "UPDATE discovery_cards SET created=? WHERE title='实时热搜'",
        (datetime.now().isoformat(),),
    )
    cards = discovery.state(store)["cards"]
    assert [r["title"] for r in cards] == [
        "开票活动",
        "实时热搜",
        "昨天科技甲",
        "昨天科技乙",
    ]
    assert not cards[1]["published"]


def test_newer_report_wins_last_daily_slot(tmp_path):
    store = Store(tmp_path)
    discovery.init(store)
    result = discovery.publish_cards(
        store,
        [article("城市道路交通规划发布", 103, 1), article("海洋研究成果公开", 55, 0)],
        [],
        day(),
        2,
        3,
        [],
    )
    assert result["created"] == 1
    assert store.rows("SELECT published FROM discovery_cards")[0]["published"] == day()


def test_content_lifetimes():
    start = datetime(2026, 12, 30, 23, 50)
    item = article("普通新闻", 20, 0)
    item.update(published=start.isoformat(), created=start.isoformat())
    for changes, hours in [
        ({}, 24),
        ({"topic": "实时热搜"}, 6),
        ({"provider": "IT之家"}, 48),
        ({"interest": 5}, 72),
        ({"kind": "idea"}, 720),
    ]:
        assert (
            discovery.expires_at(dict(item, **changes), "2026-12-30")
            == start.timestamp() + hours * 3600
        )
    item.update(ticket_date="2026-12-31", starts_at="2027-01-03", ends_at="2027-01-05")
    assert discovery.expires_at(item, "2026-12-30") == datetime(2027, 1, 6).timestamp()


def test_daily_rounds_and_budget(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        disc = c._transport.app.state.discovery
        cfg = dict(
            enabled=True,
            content_mode="news",
            schedule_hour=10,
            schedule_minute=15,
            daily_searches=5,
        )
        state = await post("discovery/config", **cfg)
        assert state["schedule"]["daily_runs"] == 1
        await post("discovery/config", **cfg, daily_runs=2)
        assert (await post("discovery/config", **cfg))["schedule"]["daily_runs"] == 2
        assert (
            await c.post("discovery/config", json=dict(cfg, daily_runs=4))
        ).status_code == 422
        midnight = datetime(2027, 1, 1, 0, 0)
        assert discovery.next_run(disc.store, at=midnight) == "2027-01-01T10:15"
        assert (
            discovery.next_run(disc.store, at=midnight.replace(hour=11))
            == "2027-01-01T18:15"
        )
        calls = []

        async def run(trigger):
            calls.append(trigger)

        monkeypatch.setattr(disc, "run", run)
        disc.store.db.execute("UPDATE discovery_config SET last_slot=''")
        for hour in [12, 14, 19, 20]:
            await disc.tick(midnight.replace(hour=hour))
        assert calls == ["schedule", "schedule"]
        await post("discovery/config", **cfg, daily_runs=3)
        assert [
            t.hour
            for t in discovery.schedule_slots(discovery.config(disc.store), midnight)
        ] == [10, 16, 22]
        assert discovery.latest_slot(
            discovery.config(disc.store), midnight
        ) == datetime(2026, 12, 31, 22, 15)

    asyncio.run(scenario(tmp_path, check))
