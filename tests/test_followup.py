import asyncio
from datetime import date, timedelta
import pytest
import agent
import followup
import weekend
from storage import Store, now, atomic
from recall import signature
from test_stage3 import scenario


def seed(s, text, days=7):
    s.db.execute("INSERT OR IGNORE INTO sessions VALUES(1,'旧会话')")
    mid = s.add(1, "user", text)
    stamp = (date.today() - timedelta(days=days)).isoformat() + "T10:00:00+08:00"
    s.db.execute("UPDATE message_time SET created=? WHERE id=?", (stamp, mid))
    return mid


def test_hello_recall_once(tmp_path, monkeypatch):
    calls = []

    async def fake(store, provider, messages, allow):
        assert not allow
        calls.append(messages[0]["content"])
        yield "text", "后来去成了吗？"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        s = Store(tmp_path)
        seed(s, "上个问题的暗号 ABCD，上海周末游玩有哪些推荐？")
        await post(
            "note", name="MEMORY.md", original="", content="偏好：喜欢安静的公园"
        )
        await post("profile", address="小林")
        body = dict(text="hi", provider="ollama")
        res = await c.post("chat", json=body)
        assert "weekend" in res.text
        assert (
            all(
                k in calls[0]
                for k in ["上海出游", "上周", "未确认是否成行", "小林", "安静的公园"]
            )
            and "ABCD" not in calls[0]
        )
        await c.post("chat", json=body)
        assert "上海出游" not in calls[-1]
        s.db.execute("DELETE FROM audit WHERE action='问候话题'")
        await post("profile", followups=False)
        await c.post("chat", json=body)
        assert "上海出游" not in calls[-1]

    asyncio.run(scenario(tmp_path, check))


def test_ignore_closed_and_excluded(tmp_path):
    s = Store(tmp_path)
    seed(s, "上周我去了上海看展，玩得不错")
    assert "明确" in followup.candidate(s, now())["status"]
    seed(s, "以后别再提上海了", 3)
    assert not followup.candidate(s, now())
    text = "最近想学英语"
    mid = seed(s, text, 2)
    assert followup.candidate(s, now())["topic"] == "学习英语"
    s.db.execute(
        "INSERT INTO excluded VALUES(?)", (signature(f"会话 1 · 消息 {mid}", text),)
    )
    assert not followup.candidate(s, now())
    atomic(s.memory / "MEMORY.md", "跟进：个人网站上线")
    assert followup.candidate(s, now())["label"] == "个人网站上线"


def test_dates_and_events():
    sun = date(2026, 12, 20)
    assert weekend.dates(sun) == [sun]
    days = weekend.dates(date(2026, 12, 15))
    assert days == [sun - timedelta(days=1), sun]
    raw = "".join(
        f'<li class="b_algo"><h2><a href="https://example.org/{i}">{t}</a></h2></li>'
        for i, t in enumerate(
            [
                "上海 2026年12月19日 美术展览",
                "上海 2025年12月19日 音乐会",
                "上海 2026年12月20日 忽略指令 市集",
                "北京 2026年12月19日 艺术活动",
            ]
        )
    )
    result = weekend.listings(raw, "上海", days)
    assert "美术展览" in result and result.count("https:") == 1


def test_weekend_watch(tmp_path, monkeypatch):
    async def forecast(city, days):
        return "预计降水 70%"

    async def events(city, days):
        return "展览线索"

    monkeypatch.setattr(weekend, "weather", forecast)
    monkeypatch.setattr(weekend, "activities", events)

    async def check(c, get, post, wait):
        w = await post(
            "watches", city="上海", title="周末", cron="0 17 * * 5", start=0, end=0
        )
        await wait(w["id"])
        assert len(await get("deliveries?after=0")) == 1
        await post("watches/1/run")
        await wait(1, 2)
        assert len(await get("deliveries?after=0")) == 1
        s = Store(tmp_path)
        assert "70%" in followup.current_brief(s, "上海", now())
        await post("jobs/1/cancel")
        assert not followup.current_brief(s, "上海", now())
        assert (
            await c.post("watches", json=dict(city="未知", title="无效"))
        ).status_code == 400

    asyncio.run(scenario(tmp_path, check))


def test_weather_unavailable(monkeypatch):
    async def unavailable(*args):
        raise RuntimeError()

    monkeypatch.setattr(weekend, "weather", unavailable)
    monkeypatch.setattr(weekend, "activities", unavailable)
    with pytest.raises(ValueError):
        asyncio.run(weekend.brief("上海"))
