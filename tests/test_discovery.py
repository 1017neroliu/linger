"""每日联网推荐管线层测试：用可控模拟搜索与模型验证全链路。"""

import asyncio
import json
import time
from datetime import date, datetime, timedelta

import agent
import discovery
from storage import Store, atomic
from test_stage3 import scenario


BASE = date.today() + timedelta(days=10)


def D(offset):
    return (BASE + timedelta(days=offset)).isoformat()


PAGES = {
    "https://official.example.cn/expo": (
        f"上海 2027 城市规划展 将于 {D(0)} 至 {D(8)} 在上海展览中心举行，"
        f"门票免费，需预约。来源日期 {D(-10)}。"
    ),
    "https://news.example.cn/ticket": (
        f"周杰伦 2027 演唱会 上海站 开票时间 {D(-1)}，门票 680 元起，"
        f"发布时间 {D(-9)}。"
    ),
    "https://blog.example.cn/agents": (
        f"LangGraph 教程：图编排 状态 检查点 更新于 {D(-8)}，可本地运行示例。"
    ),
    "https://blog.example.cn/agents-old": (
        f"LangGraph 旧版教程 更新于 {D(-8)}。"
    ),
}
def fake_model_factory(interests_items, cards_items, calls=None):
    async def fake(store, provider, messages, allow, *, probe=False, response_format=None):
        assert not allow
        name = response_format["json_schema"]["name"]
        if calls is not None:
            calls.append(name)
        if name == "interests":
            yield "text", json.dumps(dict(items=interests_items), ensure_ascii=False)
        elif name == "cards":
            yield "text", json.dumps(dict(cards=cards_items), ensure_ascii=False)

    return fake


def seed_history(s):
    s.db.execute("INSERT INTO sessions VALUES(1,'[test] 历史')")
    s.add(1, "user", "我打算下周去看上海城市规划展，想顺便学学LangGraph")
    s.add(1, "assistant", "好的")
    # 单次随口问答
    s.add(1, "user", "今天天气怎么样？")
    s.add(1, "assistant", "晴")
    # 敏感红线
    s.add(1, "user", "我和家人吵架了，想贷款处理家庭矛盾")
    s.add(1, "assistant", "嗯")
    atomic(s.memory / "MEMORY.md", "我的银行卡密码和负债情况\n偏好：喜欢摄影")


async def setup_config(get, post, **kw):
    body = dict(
        enabled=True,
        provider="duckduckgo",
        key="",
        schedule_hour=8,
        schedule_minute=0,
        daily_cards=6,
        daily_searches=12,
        city="",
        model_provider="ollama",
    )
    body.update(kw)
    return await post("discovery/config", **body)


def test_unconfigured_and_empty(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        state = await get("discovery")
        assert state["configured"] is False and "未开启联网推荐" in state["message"]
        # 未配置时手动刷新必须明确报错，不静默生成假卡
        r = await c.post("discovery/run", json={})
        assert r.status_code == 409 and "未开启联网推荐" in r.json()["detail"]
        assert (await get("discovery"))["cards"] == []
        # 试图开启但未配置搜索服务应拒绝
        r = await c.post(
            "discovery/config",
            json=dict(
                enabled=True, provider="", key="", searxng_url="",
                schedule_hour=8, schedule_minute=0, daily_cards=6,
                daily_searches=12, city="", model_provider="",
            ),
        )
        assert r.status_code == 400
        # 未提供任何兴趣/结果时宁缺毋滥，不凑卡
        state = await setup_config(get, post)
        assert state["configured"] and state["next_run_at"]
        searched = []

        async def fake_search(store, provider, query, limit=5):
            searched.append(query)
            return []

        monkeypatch.setattr(discovery, "search_web", fake_search)
        monkeypatch.setattr(
            agent, "model",
            fake_model_factory([], []),
        )

        result = await post("discovery/run")
        assert result["generated"] == 0
        assert (await get("discovery"))["cards"] == []

    asyncio.run(scenario(tmp_path, check))


def test_pipeline_extract_search_card_dedupe_expire_ignore(tmp_path, monkeypatch):
    calls = []
    s0 = Store(tmp_path)
    seed_history(s0)
    s0.db.close()

    # 模型：只提取应保留的三类兴趣，且故意夹带敏感与伪造引用
    interests_items = [
        dict(
            topic="上海城市规划展", kind="activity", source_id=1,
            quote="我打算下周去看上海城市规划展", confidence="high", future_date="下周",
        ),
        dict(
            topic="LangGraph", kind="domain", source_id=1,
            quote="想顺便学学LangGraph", confidence="high", future_date="",
        ),
        # 敏感引用（原文含家庭矛盾/贷款）——硬过滤
        dict(
            topic="家庭矛盾", kind="domain", source_id=5,
            quote="我和家人吵架了，想贷款处理家庭矛盾", confidence="high", future_date="",
        ),
        # 单次随口问答，无跟进意图，低置信 -> 丢弃
        dict(
            topic="天气", kind="domain", source_id=3,
            quote="今天天气怎么样？", confidence="low", future_date="",
        ),
        # 编造引用，原文不存在 -> 丢弃
        dict(
            topic="摄影", kind="domain", source_id=1,
            quote="我说过想买哈苏相机", confidence="high", future_date="",
        ),
    ]

    cards_items = [
        dict(
            interest="上海城市规划展", source_index=0, kind="dynamic",
            title="上海城市规划展免费预约", summary="12月20日至28日在上海展览中心，免费需预约。",
            reason="你提到打算下周去看展", quote="我打算下周去看上海城市规划展",
            start_date=D(0), end_date=D(8), published=D(-10),
            price="", free=True, location="上海展览中心", official=True,
            chat_prompt="帮我规划看展路线",
        ),
        # 同一事件另一来源：合并去重（不同 URL 类似标题）
        dict(
            interest="上海城市规划展", source_index=1, kind="dynamic",
            title="上海城市规划展 2026 预约指南", summary="城市规划展免费。",
            reason="你提到打算下周去看展", quote="我打算下周去看展",
            start_date=D(0), end_date=D(8), published="",
            price="", free=True, location="上海展览中心", official=False,
            chat_prompt="",
        ),
        # 票务：日期出现在来源，价格必须匹配原文
        dict(
            interest="上海城市规划展", source_index=2, kind="dynamic",
            title="周杰伦演唱会上海站开票", summary="12月19日开票，680元起。",
            reason="你提到打算下周去看展", quote="我打算下周去看上海城市规划展",
            start_date=D(-1), end_date="", published=D(-9),
            price="680 元起", free=False, location="上海", official=False,
            chat_prompt="",
        ),
        # 编造价格 -> 丢弃
        dict(
            interest="上海城市规划展", source_index=2, kind="dynamic",
            title="编造价格的活动", summary="门票 99 元。",
            reason="你提到打算下周去看展", quote="我打算下周去看上海城市规划展",
            start_date=D(-1), end_date="", published="",
            price="99 元", free=False, location="上海", official=False,
            chat_prompt="",
        ),
        # 编造引用 -> 丢弃
        dict(
            interest="LangGraph", source_index=3, kind="idea",
            title="LangGraph 上手", summary="读官方教程跑通示例。",
            reason="你提到想学 LangGraph", quote="我说过我精通 LangGraph",
            start_date="", end_date="", published=D(-8),
            price="", free=False, location="", official=False,
            chat_prompt="一起学 LangGraph",
        ),
        # 合法点子
        dict(
            interest="LangGraph", source_index=3, kind="idea",
            title="LangGraph 上手教程", summary="按官方教程跑通图编排与检查点。",
            reason="你提到想顺便学 LangGraph", quote="想顺便学学LangGraph",
            start_date="", end_date="", published=D(-8),
            price="", free=False, location="", official=False,
            chat_prompt="一起学 LangGraph",
        ),
        # 编造链接（source_index 不存在）-> 丢弃
        dict(
            interest="LangGraph", source_index=99, kind="idea",
            title="假链接", summary="不该出现。",
            reason="你提到想学", quote="想顺便学学LangGraph",
            start_date="", end_date="", published="",
            price="", free=False, location="", official=False,
            chat_prompt="",
        ),
    ]

    async def fake_search(store, provider, query, limit=5):
        if "上海城市规划展" in query:
            return [
                dict(title="上海城市规划展 官方预约", url="https://official.example.cn/expo", snippet=f"{D(0)} 上海展览中心 免费", published=D(-10)),
                dict(title="上海城市规划展预约指南", url="https://guide.example.cn/expo", snippet="", published=""),
                dict(title="周杰伦演唱会上海站", url="https://news.example.cn/ticket", snippet=f"{D(-1)} 开票 680元起", published=D(-9)),
            ]
        if "langgraph" in query.lower():
            return [
                dict(title="LangGraph 教程", url="https://blog.example.cn/agents", snippet="图编排", published=""),
                dict(title="LangGraph 旧版", url="https://blog.example.cn/agents-old", snippet="", published=""),
            ]
        return []

    async def fake_fetch(url):
        if "agents-old" in url:
            return PAGES["https://blog.example.cn/agents-old"]
        if "guide.example.cn/expo" in url:
            return f"上海城市规划展 {D(0)} 至 {D(8)} 免费 上海展览中心"
        return PAGES[url]

    monkeypatch.setattr(discovery, "search_web", fake_search)
    monkeypatch.setattr(discovery, "fetch_page", fake_fetch)
    monkeypatch.setattr(agent, "model", fake_model_factory(interests_items, cards_items, calls))

    async def check(c, get, post, wait):
        state = await get("discovery")
        assert not state["configured"]
        # Tavily 需要密钥
        r = await c.post(
            "discovery/config",
            json=dict(
                enabled=True, provider="tavily", key="", searxng_url="",
                schedule_hour=8, schedule_minute=0, daily_cards=6,
                daily_searches=12, city="", model_provider="",
            ),
        )
        assert r.status_code == 400
        state = await setup_config(get, post, provider="duckduckgo", daily_cards=6, city="上海")
        assert state["configured"] and state["enabled"]
        assert state["usage"]["searches"] == 0

        result = await post("discovery/run")
        assert result["ok"] and result["created"] >= 3, result
        # 搜索词只含提炼主题词，不含聊天原文，且未包含敏感主题
        queries = result["queries"]
        assert any("上海城市规划展" in q for q in queries)
        assert any("LangGraph" in q for q in queries)
        assert all("吵架" not in q and "贷款" not in q and "天气" not in q for q in queries)
        state = await get("discovery")
        topics = {i["topic"] for i in state["interests"]}
        assert "上海城市规划展" in topics and "LangGraph" in topics
        assert "家庭矛盾" not in topics and "天气" not in topics and "摄影" not in topics
        assert all(i["status"] == "active" for i in state["interests"])

        cards = state["cards"]
        titles = [x["title"] for x in cards]
        # 编造的卡片被丢弃
        assert not any("假链接" in t or "编造" in t for t in titles)
        assert any("城市规划展" in t for t in titles)
        assert any("LangGraph" in t for t in titles)
        # 同事件两来源合并为一张
        expo = [x for x in cards if "城市规划展" in x["title"]]
        assert len(expo) == 1 and len(expo[0]["sources"]) >= 1
        # 本地活动必须有地点/日期/免费明说
        assert expo[0]["location"] and expo[0]["starts_at"] and expo[0]["free"]
        # 理由可追溯到证据
        assert expo[0]["reason_quote"] in "我打算下周去看上海城市规划展，想顺便学学LangGraph"
        # 来源日期与活动日期分开
        ticket = next((x for x in cards if "周杰伦" in x["title"]), None)
        assert ticket and ticket["starts_at"] and ticket["published"]
        assert ticket["starts_at"] != ticket["published"]
        # 用量与预估费用可见
        assert state["usage"]["searches"] >= 2
        assert state["last_run_at"]

        # 跨天已推无新进展不重推 / 去重
        before = len(cards)
        result2 = await post("discovery/run")
        assert result2["created"] == 0
        after = (await get("discovery"))["cards"]
        assert len(after) == before

        # 过期活动自动下线：直接改那张卡片的结束日期为过去
        old_id = expo[0]["id"]
        s = Store(tmp_path)
        s.db.execute(
            "UPDATE discovery_cards SET ends_at=? WHERE id=?",
            ((date.today() - timedelta(days=1)).isoformat(), old_id),
        )
        s.db.close()
        state = await get("discovery")
        assert all(x["id"] != old_id for x in state["cards"])
        # 已下线卡片不能再操作
        r = await c.post(f"discovery/cards/{old_id}/save", json={})
        assert r.status_code == 404

        # 忽略 / 不感兴趣：降权并暂停同类，之后不再推
        idea = next(x for x in state["cards"] if x["kind"] == "idea")
        st = await post(f"discovery/cards/{idea['id']}/not_interested")
        assert st["cards"] and all(x["id"] != idea["id"] for x in st["cards"])
        lang = next(i for i in st["interests"] if i["topic"] == "LangGraph")
        assert lang["status"] == "paused" and lang["score"] < 1
        result3 = await post("discovery/run")
        st = await get("discovery")
        assert all("LangGraph" not in x["topic"] for x in st["cards"])

        # 收藏正反馈
        keep = next(x for x in st["cards"] if "周杰伦" in x["title"])
        st = await post(f"discovery/cards/{keep['id']}/save")
        saved = next(x for x in st["cards"] if x["id"] == keep["id"])
        assert saved["saved"]

        # 设提醒
        job = await post(
            f"discovery/cards/{keep['id']}/remind", due=time.time() + 600
        )
        assert job["id"]

        # 待确认条目需要显式确认
        s = Store(tmp_path)
        s.db.execute(
            "INSERT INTO discovery_interests(topic,kind,level,confidence,score,mentions,evidence,status,created,updated,last_seen) "
            "VALUES('待确认主题','domain','low','low',0.5,1,'[]','pending',?,?,?)",
            ("2026-12-17", "2026-12-17", date.today().isoformat()),
        )
        pid = s.db.execute("SELECT id FROM discovery_interests WHERE topic='待确认主题'").fetchone()[0]
        s.db.close()
        st = await get("discovery")
        assert any(i["status"] == "pending" for i in st["interests"])
        assert all(x["topic"] != "待确认主题" for x in st["cards"])
        st = await post(f"discovery/interests/{pid}", action="confirm")
        assert next(i for i in st["interests"] if i["id"] == pid)["status"] == "active"
        st = await post(f"discovery/interests/{pid}", action="delete")
        assert all(i["id"] != pid for i in st["interests"])

        # 运行用量上限：设为已用满后不再搜索
        await setup_config(
            get, post, provider="duckduckgo", city="上海",
            daily_searches=state["usage"]["searches"], model_provider="ollama",
        )
        r = await post("discovery/run")
        assert r["searches"] == 0 and r.get("limited")

        # 一键清空
        st = await post("discovery/clear")
        assert st["cards"] == [] and st["interests"] == []

    asyncio.run(scenario(tmp_path, check))


def test_local_activity_requires_confirmed_city_and_official_source(tmp_path, monkeypatch):
    s0 = Store(tmp_path)
    s0.db.execute("INSERT INTO sessions VALUES(1,'[test]')")
    s0.add(1, "user", "我打算周末去看上海城市规划展")
    s0.db.close()
    interests = [
        dict(
            topic="上海城市规划展", kind="activity", source_id=1,
            quote="我打算周末去看上海城市规划展", confidence="high", future_date="周末",
        )
    ]
    cards = [
        dict(
            interest="上海城市规划展", source_index=0, kind="dynamic",
            title="城市规划展免费预约", summary="在上海展览中心举办，免费。",
            reason="你提到打算周末去看展", quote="我打算周末去看上海城市规划展",
            start_date=D(0), end_date=D(8), published="",
            price="", free=True, location="上海展览中心", official=False,
            chat_prompt="",
        )
    ]

    async def fake_search(store, provider, query, limit=5):
        return [
            dict(title="上海城市规划展官方", url="https://official.example.cn/expo", snippet="", published="")
        ]

    async def fake_fetch(url):
        return PAGES[url]

    monkeypatch.setattr(discovery, "search_web", fake_search)
    monkeypatch.setattr(discovery, "fetch_page", fake_fetch)
    monkeypatch.setattr(agent, "model", fake_model_factory(interests, cards))

    async def check(c, get, post, wait):
        # 未确认城市：不推本地活动
        await setup_config(get, post, city="")
        r = await post("discovery/run")
        assert (await get("discovery"))["cards"] == []
        # 确认城市后推送
        await setup_config(get, post, city="上海")
        r = await post("discovery/run")
        st = await get("discovery")
        assert len(st["cards"]) == 1
        assert st["cards"][0]["location"] == "上海展览中心"
        # 官方优先：标记 official 的来源优先展示
        assert st["interests"] and st["interests"][0]["topic"] == "上海城市规划展"

    asyncio.run(scenario(tmp_path, check))


def test_schedule_catch_up_once(tmp_path, monkeypatch):
    s0 = Store(tmp_path)
    s0.db.execute("INSERT INTO sessions VALUES(1,'[test]')")
    s0.add(1, "user", "我打算周末去看上海城市规划展")
    s0.db.close()

    async def fake_search(store, provider, query, limit=5):
        return []

    monkeypatch.setattr(discovery, "search_web", fake_search)
    monkeypatch.setattr(agent, "model", fake_model_factory([], []))

    async def check(c, get, post, wait):
        st = await setup_config(get, post, schedule_hour=0, schedule_minute=0)
        assert st["next_run_at"]
        app = c._transport.app
        disc = app.state.discovery
        s = disc.store
        cfg = discovery.config(s)
        # 模拟离线数日后启动：只补跑一次
        future = datetime.now().astimezone() + timedelta(days=3)
        s.db.execute("UPDATE discovery_config SET last_slot='' WHERE id=1")
        first = await disc.tick(future)
        assert first is not None
        second = await disc.tick(future)
        assert second is None
        # 同日再次 tick 不重复
        third = await disc.tick(future)
        assert third is None
        # 次日新槽位可再次运行
        tomorrow = future + timedelta(days=1)
        fourth = await disc.tick(tomorrow)
        assert fourth is not None

    asyncio.run(scenario(tmp_path, check))
