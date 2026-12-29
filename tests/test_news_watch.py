import asyncio
from datetime import datetime
import json
import time

import pytest
import discovery
from core import news_watch as news
from storage import Store
from test_stage3 import scenario

NOW = datetime(2026, 12, 28, 15, 30).timestamp()
TITLE = "杭州交警通报一起交通事故：多人受伤，肇事司机已被控制"


def row(title=TITLE, source="澎湃新闻", offset=0, verified=True):
    return dict(
        title=title,
        source=source,
        url="https://www.thepaper.cn/" + str(abs(hash((title, source)))),
        stamp=NOW - offset,
        verified=verified,
        timed=True,
    )


def store_at(path):
    s = Store(path)
    discovery.init(s)
    s.db.execute(
        "UPDATE discovery_config SET enabled=1,city='上海',daily_cards=3,daily_searches=0"
    )
    news.save(s, "settings", news.Settings(enabled=True).model_dump())
    return s


def test_cross_city_merge_and_restart(tmp_path):
    s = store_at(tmp_path)
    items = [
        row("媒体：杭州延安路学士路口发生车祸，多人受伤", offset=1200),
        row(),
        row("杭州交警通报一起交通事故 两人伤势较重 司机排除酒驾嫌疑", "中新网滚动"),
    ]
    events = news.integrate([], items + items, ["上海"], NOW)
    assert len(events) == 1 and len(events[0]["reports"]) == 3
    news.save(s, "events", events)
    assert news.deliver(s, NOW)["event"] == events[0]["id"]
    assert not news.deliver(s, NOW + 1801)
    s.db.close()
    s = store_at(tmp_path)
    assert not news.deliver(s, NOW + 3600)
    assert len(s.rows("SELECT * FROM activity_items WHERE announced=1")) == 1
    log = json.loads(
        s.rows("SELECT result FROM audit WHERE action='主动推送'")[0]["result"]
    )
    assert log["score"] >= news.THRESHOLD and len(log["sources"]) == 3
    s.db.close()


@pytest.mark.parametrize(
    "candidate",
    [
        row("杭州网红餐厅今天开业，现场排起长龙"),
        row("警方通报杭州交通事故：无人伤亡"),
        row("网传杭州交通事故多人受伤，警方通报不实"),
        row("杭州交警通报交通事故演练多人受伤"),
        row("杭州交警通报交通事故一人受伤"),
        row("杭州发生交通事故多人受伤"),
        row(verified=False),
        row(offset=10801),
        dict(row(), timed=False),
    ],
)
def test_skip_noise_even_when_trending(candidate):
    event = news.merge([], candidate, ["杭州"])
    event["mode"] = "follow"
    assert not news.evaluate(event, NOW, ["杭州"], [candidate["title"]], ["杭州"])[
        "eligible"
    ]


def test_multiple_reports_and_city_separation():
    events = []
    for city in ["杭州", "宁波"]:
        for name in ["中新网滚动", "澎湃新闻"]:
            news.merge(events, row(city + "市中心发生交通事故多人受伤", name), ["上海"])
    assert len(events) == 2
    assert all(news.evaluate(e, NOW, ["上海"], [], [])["eligible"] for e in events)


def test_limits_follow_and_opt_out(tmp_path):
    s = store_at(tmp_path)
    events = []
    event = news.merge(events, row(), [])
    news.save(s, "events", events)
    s.db.execute("UPDATE rhythm SET start=15,end=17")
    assert not news.deliver(s, NOW)
    s.db.execute("UPDATE rhythm SET start=0,end=0,cap=0")
    assert not news.deliver(s, NOW)
    s.db.execute("UPDATE rhythm SET cap=1")
    event["mode"] = "mute"
    news.save(s, "events", events)
    assert not news.deliver(s, NOW)
    event["mode"] = "follow"
    news.save(s, "events", events)
    assert news.deliver(s, NOW)
    events = news.load(s, "events", [])
    news.merge(
        events, row("杭州交警再次通报交通事故：多人受伤，搜救结束", offset=-3601), []
    )
    news.save(s, "events", events)
    assert not news.deliver(s, NOW + 3602)
    s.db.execute("UPDATE rhythm SET cap=3")
    assert "再次通报" in news.deliver(s, NOW + 3602)["content"]
    assert not news.deliver(s, NOW + 7204)
    s.db.close()


def test_refresh_independent_of_limits_and_partial_failure(tmp_path, monkeypatch):
    seen = []

    async def fake(name):
        seen.append(name)
        if name == "央视网":
            raise ValueError("offline")
        if name == "澎湃时事":
            return [
                dict(
                    title=TITLE,
                    published=datetime.now().isoformat(timespec="seconds"),
                    url="https://www.thepaper.cn/newsDetail_forward_123",
                )
            ]
        return []

    async def page(url):
        return TITLE

    monkeypatch.setattr(news, "fetch", fake)
    monkeypatch.setattr(discovery, "fetch_page", page)

    async def check(c, get, post, wait):
        app = c._transport.app
        s = app.state.discovery.store
        assert not (await get("news"))["running"]
        assert not seen
        s.db.execute(
            "UPDATE discovery_config SET enabled=1,city='上海',daily_searches=0"
        )
        s.db.execute("UPDATE rhythm SET start=0,end=0,cap=2")
        s.db.executemany(
            "INSERT INTO discovery_cards(day) VALUES(?)",
            [(datetime.now().date().isoformat(),)] * 3,
        )
        news.save(
            s, "settings", news.Settings(enabled=True, cities=["宁波"]).model_dump()
        )
        w = app.state.news_watch
        await w.refresh()
        await w.notify()
        await w.refresh()
        info = await get("news")
        assert info["events"][0]["sent"] and info["checks"]["央视网"]["error"]
        assert len(seen) == len(news.SOURCES)
        assert await post("digest") is None
        assert (await get("activity"))[0]["kind"] == "重要新闻"
        ident = info["events"][0]["id"]
        assert (await post(f"news/{ident}/mute"))["events"][0]["mode"] == "mute"
        assert not (await post("news/settings", enabled=False))["running"]
        await post("discovery/clear")
        assert not (await get("news"))["events"]

    asyncio.run(scenario(tmp_path, check))


def test_feed_parsing_and_origin():
    data = {
        "props": {
            "pageProps": {
                "items": [
                    {
                        "publishTime": "2026-12-28 15:10:00",
                        "contId": "123",
                        "name": TITLE,
                    }
                ]
            }
        }
    }
    raw = f'<script id="__NEXT_DATA__">{json.dumps(data)}</script>'.encode()
    (item,) = news.parse("澎湃时事", raw)
    assert news.article("澎湃时事", item, NOW)["timed"]
    assert not news.article("澎湃时事", dict(item, url="https://example.org/abc"), NOW)
    assert not news.article("澎湃时事", item, NOW - 3600)
    raw = '<li><div class="dd_bt"><a href="/sh/2026/12-28/1.shtml">杭州发生一起事故</a></div><div class="dd_time">12-28 15:00</div></li>'
    (item,) = news.parse("中新网滚动", raw.encode())
    assert news.article("中新网滚动", item, NOW)["stamp"] == NOW - 1800


def test_timer_multiple_cycles_without_filler(tmp_path, monkeypatch):
    from jobs import Jobs
    from types import SimpleNamespace

    clock = NOW
    called = []

    async def sample(name):
        called.append(name)
        if name == "澎湃时事":
            return [
                dict(
                    title="今日上海新开放多条城市步道",
                    url="https://www.thepaper.cn/newsDetail_forward_1234",
                    published=datetime.fromtimestamp(clock).isoformat(),
                )
            ]
        return []

    s = store_at(tmp_path)
    watch = news.Watch(Jobs(s))
    monkeypatch.setattr(news, "time", SimpleNamespace(time=lambda: clock))
    monkeypatch.setattr(news, "fetch", sample)

    async def test():
        nonlocal clock
        for offset in (0, 299, 300, 600, 1800):
            clock = NOW + offset
            await watch.refresh()
            await watch.notify()
        assert called.count("澎湃时事") == 4
        assert called.count(news.news_agent.TRENDING) == 3
        assert called.count("央视网") == 2
        assert not s.rows("SELECT * FROM activity_items")
        assert s.rows("SELECT count FROM rhythm")[0]["count"] == 0
        assert len(news.load(s, "events", [])) == 1

    asyncio.run(test())
    s.db.close()


def test_new_event_cooldown_and_reduced_notifications(tmp_path):
    s = store_at(tmp_path)
    events = news.integrate(
        [], [row(), row("宁波消防通报商场火灾多人被困", offset=60)], [], NOW
    )
    news.save(s, "events", events)
    assert news.deliver(s, NOW)
    assert news.deliver(s, NOW + 1799) is None
    s.db.execute("INSERT INTO reduced_notifications VALUES(1,?)", (NOW + 3600,))
    assert news.deliver(s, NOW + 1801) is None
    assert news.deliver(s, NOW + 3601)
    assert len(s.rows("SELECT * FROM activity_items")) == 2
    s.db.close()
