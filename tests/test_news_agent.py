"""隔离验证推荐 Agent 的工具选择、读取边界和任务控制。"""

import asyncio
import json
from datetime import date, timedelta

import pytest

import agent
import discovery
import news_agent
from test_stage3 import scenario


def sample_feed(name):
    title = "城市绿道新线路正式开放"
    url = "https://www.chinanews.com.cn/example.html"
    return news_agent.parse_feed(
        name,
        f"""<rss><channel>
        <item><link>{url}</link><title>{title}</title><pubDate>{date.today()}</pubDate>
        <description>未经证实的摘要</description></item>
        <item><link>https://unrelated.example/</link><title>不匹配</title><pubDate>{date.today()}</pubDate></item>
        <item><link>{url}</link><title>已过期</title><pubDate>{date.today()-timedelta(days=5)}</pubDate></item>
        </channel></rss>""".encode(),
    )


def test_rss_validation():
    assert len(sample_feed("中新网")) == 1
    with pytest.raises(ValueError):
        news_agent.parse_feed("中新网", b"<rss>")


async def feed(name):
    return sample_feed(name) if name == "中新网" else []


async def article(url):
    return "城市绿道新线路正式开放\n这是测试原文，只用于校验公开新闻标题。"


def test_news_without_model_or_history(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("仅公开资讯不应读取历史、调用模型或提交关键词")

    for func in ("active_interests", "extract_interests", "search_web", "ask_model"):
        monkeypatch.setattr(discovery, func, unexpected)
    monkeypatch.setattr(news_agent, "read_feed", feed)
    monkeypatch.setattr(discovery, "fetch_page", article)

    async def check(c, get, post, wait):
        cfg = await post(
            "discovery/config", enabled=True, content_mode="news", daily_searches=2
        )
        assert cfg["provider"] == "auto" and not cfg["has_key"]
        result = await post("discovery/run")
        assert result["searches"] == 2 and result["created"] == 1
        st = await get("discovery")
        (card,) = st["cards"]
        assert card["public_news"] and not card["reason_quote"] and not st["interests"]
        assert "未经证实" not in card["summary"]
        assert st["usage"] == dict(searches=2, cost=0)
        assert (await post("discovery/run"))["limited"]
        assert (await post(f"discovery/cards/{card['id']}/save"))["cards"][0]["saved"]
        assert not (await post(f"discovery/cards/{card['id']}/ignore"))["cards"]
        await post(
            "discovery/config", enabled=True, content_mode="news", daily_searches=4
        )
        assert not (await post("discovery/run"))["generated"]

    asyncio.run(scenario(tmp_path, check))


def test_planner_search_read_replan_and_stop(tmp_path, monkeypatch):
    calls, reads, searches = [], [], []
    text = "我想学摄影，周末再练习"

    async def model(store, provider, messages, allow, **kw):
        assert not allow
        name = kw["response_format"]["json_schema"]["name"]
        payload = json.loads(messages[-1]["content"])
        calls.append(name)
        if name == "interests":
            assert "工资" not in str(payload)
            reply = dict(
                items=[
                    dict(
                        topic="摄影",
                        source_id=1,
                        kind="domain",
                        quote=text,
                        confidence="high",
                    )
                ]
            )
        elif name == "search_plan":
            assert text not in str(payload)
            if payload["round"] == 1:
                reply = dict(
                    items=[
                        dict(id=1, angle="news", query=text),
                        dict(id=998, angle="practice"),
                    ]
                )
            elif payload["round"] == 2:
                assert not payload["verified"]
                reply = dict(items=[dict(id=1, angle="practice")])
            else:
                assert "曝光" in payload["verified"][0]["excerpt"]
                reply = dict(items=[])
        else:
            assert name == "cards" and "曝光" in payload["search_results"][0]["snippet"]
            reply = dict(
                cards=[
                    dict(
                        interest="摄影",
                        source_index=0,
                        title="摄影入门",
                        kind="idea",
                        summary="练习曝光",
                        quote=text,
                    )
                ]
            )
        yield "text", json.dumps(reply)

    async def search(store, engine, query, limit):
        searches.append((engine, query))
        return [dict(url=f"https://example.org/{engine}", title="摄影入门")]

    async def read(url):
        reads.append(url)
        if "duckduckgo" in url:
            return "这个页面讲的是城市道路改造，内容与用户主题无关。"
        return "摄影入门指南：对照不同光圈，在户外练习曝光与快门设置。"

    monkeypatch.setattr(agent, "model", model)
    monkeypatch.setattr(discovery, "search_web", search)
    monkeypatch.setattr(discovery, "fetch_page", read)
    monkeypatch.setattr(
        news_agent, "read_feed", lambda name: pytest.fail("个人模式不读取 RSS")
    )

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        s.add(1, "user", text)
        s.add(1, "user", "我想知道对方的工资")
        await post(
            "discovery/config", enabled=True, content_mode="personal", city="上海"
        )
        assert (await post('discovery/run'))['searches']==0
        await post('discovery/interests/1',action='confirm')
        result = await post("discovery/run")
        assert result["generated"] == 1
        assert calls == [
            "interests",
            "search_plan",
            "search_plan",
            "search_plan",
            "cards",
        ]
        assert searches == [
            ("duckduckgo", "摄影 最新 新闻 进展"),
            ("bing", "摄影 实践 教程 示例"),
        ]
        assert len(reads) == 2
        state = await get("discovery")
        assert state["cards"][0]["url"] == "https://example.org/bing"
        assert state["progress"]["round"] == 3 and not state["progress"]["running"]

    asyncio.run(scenario(tmp_path, check))


def test_mixed_fallback_and_budget(tmp_path, monkeypatch):
    async def failed(*args):
        raise discovery.DiscoveryFailed("本机模型不可用")

    monkeypatch.setattr(discovery, "extract_interests", failed)
    monkeypatch.setattr(news_agent, "read_feed", feed)
    monkeypatch.setattr(discovery, "fetch_page", article)

    async def check(c, get, post, wait):
        st = await post("discovery/config", enabled=True, daily_searches=1)
        assert st["content_mode"] == "mixed"
        await post("discovery/run")
        st = await get("discovery")
        assert len(st["cards"]) == 1 and "仅收集公开资讯" in st["last_status"]
        assert st["usage"]["searches"] == 1

    asyncio.run(scenario(tmp_path, check))


def test_cancel_and_exclusion(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        entered = asyncio.Event()

        async def slow(name):
            entered.set()
            await asyncio.sleep(30)

        monkeypatch.setattr(news_agent, "read_feed", slow)
        await post("discovery/config", enabled=True, content_mode="news")
        run = asyncio.create_task(post("discovery/run"))
        await asyncio.wait_for(entered.wait(), 3)
        progress = await get("discovery/progress")
        assert progress["running"] and progress["searches"] == 1
        assert (await c.post("discovery/run", json={})).status_code == 409
        assert (await c.post("discovery/clear", json={})).status_code == 409
        await post("discovery/stop")
        assert (await run)["cancelled"]
        st = await get("discovery")
        assert st["usage"]["searches"] == 1 and not st["cards"]
        assert not st["progress"]["running"] and "停止" in st["last_status"]

    asyncio.run(scenario(tmp_path, check))


def test_recent_first_and_backfill(tmp_path, monkeypatch):
    batches = []

    async def ingest(store, provider, system, payload, name, schema):
        batches.append([entry["id"] for entry in payload["sources"]])
        return dict(items=[])

    monkeypatch.setattr(discovery, "ask_model", ingest)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        for i in range(90):
            store.add(1, "user", f"历史片段 {i}")
        await post("discovery/config", enabled=True, content_mode="personal")
        await post("discovery/run")
        store.add(1, "user", "今天的新话题")
        for _ in range(3):
            await post("discovery/run")
        assert batches == [list(range(11, 91)), [91], list(range(1, 11))]

    asyncio.run(scenario(tmp_path, check))


def test_saved_searxng_survives_news_mode(tmp_path, monkeypatch):
    calls = []

    async def search(store, engine, query, limit):
        calls.append((engine, query))
        return []

    async def ingest(store, provider, system, payload, name, schema):
        assert name == "interests"
        return dict(
            items=[
                dict(
                    topic="摄影",
                    source_id=1,
                    kind="domain",
                    quote="我想学摄影",
                    confidence="high",
                )
            ]
        )

    monkeypatch.setattr(discovery, "ask_model", ingest)
    monkeypatch.setattr(discovery, "search_web", search)
    monkeypatch.setattr(news_agent, "read_feed", feed)
    monkeypatch.setattr(discovery, "fetch_page", article)

    async def check(c, get, post, wait):
        c._transport.app.state.discovery.store.add(1, "user", "我想学摄影")
        options = dict(
            enabled=True, provider="searxng", searxng_url="http://localhost:8080"
        )
        await post("discovery/config", **options)
        st = await post("discovery/config", enabled=True, content_mode="news")
        assert (
            st["provider"] == "searxng" and st["searxng_url"] == options["searxng_url"]
        )
        await post("discovery/run")
        assert not calls
        await post("discovery/config", **options)
        assert (await post('discovery/run'))['searches']==0
        await post('discovery/interests/1',action='confirm')
        await post("discovery/run")
        assert calls == [("searxng", "摄影 教程 最新")]
        assert not (await get("discovery"))["cards"]

    asyncio.run(scenario(tmp_path, check))


def test_compatible_model_formats():
    assert discovery.parse_response(
        '\ufeff说明\n```json\n{"items": []}\n```', "interests"
    ) == {"items": []}
    assert discovery.parse_response("[]", "cards") == {"cards": []}
    for raw in ("", "not JSON", '{"items": [', '{"items":[false]}'):
        with pytest.raises(discovery.InvalidModelOutput, match="提取兴趣失败"):
            discovery.parse_response(raw, "interests")


def test_local_plan_after_invalid_output(tmp_path, monkeypatch):
    queries = []

    async def model(store, provider, messages, allow, **kw):
        name = kw["response_format"]["json_schema"]["name"]
        if name == "interests":
            yield (
                "text",
                '```json\n{"items":[{"topic":"摄影","kind":"domain","quote":"我想学摄影","source_id":1,"confidence":"high"}]}\n```',
            )
        elif name == "search_plan":
            yield "text", "unexpected response"
        else:
            pytest.fail("没有原文，不应生成卡片")

    async def search(store, engine, query, limit):
        queries.append((engine, query))
        return []

    monkeypatch.setattr(agent, "model", model)
    monkeypatch.setattr(discovery, "search_web", search)

    async def check(c, get, post, wait):
        c._transport.app.state.discovery.store.add(1, "user", "我想学摄影")
        await post(
            "discovery/config", enabled=True, content_mode="personal", daily_searches=2
        )
        assert (await post('discovery/run'))['searches']==0
        await post('discovery/interests/1',action='confirm')
        result = await post("discovery/run")
        assert result["searches"] == 2 and not result["generated"]
        assert queries == [
            ("duckduckgo", "摄影 最新 新闻 进展"),
            ("bing", "摄影 官网 公告 发布时间"),
        ]
        assert "本地检索计划" in (await get("discovery"))["last_status"]

    asyncio.run(scenario(tmp_path, check))


def test_personal_empty_and_explicit_follow(tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow, **kw):
        name = kw["response_format"]["json_schema"]["name"]
        if name == "search_plan":
            yield "text", '{"items":[{"id":1,"angle":"practice"}]}'
        elif name == "cards":
            yield (
                "text",
                json.dumps(
                    dict(
                        cards=[
                            dict(
                                interest="摄影",
                                source_index=0,
                                kind="idea",
                                title="摄影练习",
                                summary="调整曝光练习",
                                quote="摄影",
                            )
                        ]
                    )
                ),
            )
        else:
            pytest.fail("手动关注不应触发重新提取")

    async def search(store, engine, query, limit):
        calls.append(query)
        return [dict(title="摄影教程", url="https://example.org/photo")]

    async def read(url):
        return "摄影练习：利用早晚光线的变化进行手动曝光的对比练习。"

    monkeypatch.setattr(agent, "model", model)
    monkeypatch.setattr(discovery, "search_web", search)
    monkeypatch.setattr(discovery, "fetch_page", read)

    async def check(c, get, post, wait):
        await post(
            "discovery/config", enabled=True, content_mode="personal", daily_searches=1
        )
        assert not (await post("discovery/run"))["searches"]
        assert "本次未搜索" in (await get("discovery"))["last_status"]
        assert (
            await c.post("discovery/interests", json={"topic": "银行卡密码"})
        ).status_code == 400
        await post("discovery/interests", topic="摄影")
        assert not calls
        assert (
            await c.post("discovery/interests", json={"topic": "摄影"})
        ).status_code == 409
        assert (await post("discovery/run"))["generated"] == 1
        assert calls == ["摄影 实践 教程 示例"]
        assert "手动关注" in (await get("discovery"))["cards"][0]["reason"]

    asyncio.run(scenario(tmp_path, check))


def test_rescan_recounts_real_mentions_and_respects_clear(tmp_path, monkeypatch):
    batches = []

    async def mock(store, provider, system, payload, name, schema):
        assert name == "interests"
        batches.append([r["id"] for r in payload["sources"]])
        if len(batches) == 1:
            return dict(items=[])
        return dict(
            items=[
                dict(
                    topic="摄影",
                    source_id=1,
                    kind="domain",
                    quote="摄影",
                    confidence="high",
                )
            ]
        )

    async def search(*args):
        return []

    monkeypatch.setattr(discovery, "ask_model", mock)
    monkeypatch.setattr(discovery, "search_web", search)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        s.add(1, "user", "摄影构图有哪些技巧")
        s.add(1, "user", "摄影光圈怎么设置")
        s.add(1, "user", "摄影师的工资")
        await post("discovery/config", provider="duckduckgo", enabled=True)
        await post("discovery/run")
        assert not (await get("discovery"))["interests"]
        result = await post("discovery/run?rescan=true")
        assert result['searches']==0
        await post('discovery/interests/1',action='confirm')
        assert (await post('discovery/run'))['searches']==1
        (topic,) = (await get("discovery"))["interests"]
        assert topic["mentions"] == 2
        assert (await c.post("discovery/run?rescan=true", json={})).status_code == 409
        await post("discovery/clear")
        await post("discovery/run?rescan=true")
        assert batches == [[1, 2], [1, 2]]

    asyncio.run(scenario(tmp_path, check))


def test_local_ai_calendar_and_trends(tmp_path, monkeypatch):
    today = date.today()
    title = "上海市出租汽车条例正式实施"
    seasonal = "冬至将至，出行提示请查收"
    desc = f"今年冬至是{today.month}月{today.day}日，上海公交有调整。"
    html = f"""<a href="/taxi.html" class="news-card-link" title="{title}"><time datetime="{today}"></time></a>
    <a class="gov-feed-card" title="{seasonal}" href="/term.html"><div class="gov-feed-date"><strong>{today.day}</strong><span>{today:%Y.%m}</span></div><p>{desc}</p></a>"""
    hot = """<a data-rank-body><span data-rank="7"></span><span data-rank-title-text>上海网约车新规</span></a>"""
    pages = {}

    async def source(name):
        if name == news_agent.SHANGHAI:
            rows = news_agent.parse_index(name, html.encode())
        elif name == news_agent.TRENDING:
            return news_agent.parse_index(name, hot.encode())
        elif name == "中新网":
            rows = [
                dict(
                    title=t,
                    url=f"https://www.ithome.com/{i}",
                    snippet="",
                    published=str(today),
                )
                for i, t in enumerate(
                    ["漳州民生服务中心开业", "新款显卡亮相", "开源 AI 智能体框架发布"]
                )
            ]
        else:
            return []
        for row in rows:
            pages[row["url"]] = (
                row["title"]
                + "\n"
                + row["snippet"]
                + "以下是经过读取的新闻原文，用来验证页面是否可以打开。"
            )
        return rows

    async def read(url):
        assert url not in ["https://www.ithome.com/0", "https://www.ithome.com/1"]
        return pages[url]

    monkeypatch.setattr(news_agent, "read_feed", source)
    monkeypatch.setattr(discovery, "fetch_page", read)

    async def check(c, get, post, wait):
        await post(
            "discovery/config",
            enabled=True,
            content_mode="news",
            city="上海市",
            daily_cards=4,
            daily_searches=3,
        )
        await post("discovery/tags", tags=["AI"])
        result = await post("discovery/run")
        assert result["created"] == 3 and result["searches"] == 3
        cards = (await get("discovery"))["cards"]
        assert {x["topic"] for x in cards} == {
            "节气出行",
            "AI",
            "实时热搜",
        }
        assert any(
            "第7名 上海网约车新规" in x["summary"] and not x["published"] for x in cards
        )
        assert any(x["ends_at"] == str(today) for x in cards)
        store = c._transport.app.state.discovery.store
        yesterday = str(today - timedelta(days=1))
        store.db.execute(
            "UPDATE discovery_cards SET day=?,ends_at=CASE WHEN topic='节气出行' THEN ? ELSE ends_at END",
            (yesterday, yesterday),
        )
        assert len((await get("discovery"))["cards"]) == 1

    asyncio.run(scenario(tmp_path, check))


def test_term_uses_source_and_exact_year():
    today = date(2026, 12, 21)
    assert news_agent.term_date("冬至提示", "今年冬至是12月22日", today) == (
        "冬至",
        date(2026, 12, 22),
    )
    assert not news_agent.term_date("冬至提示", "2025年冬至是12月22日", today)
    assert not news_agent.term_date("冬至提示", "冬至已经过去", today)


def test_unseen_tag_patterns_and_city_independence():
    tags = [dict(topic="蓝鲸 迁徙", effective=3)]
    assert (
        news_agent.rank_news(
            "中新网", dict(title="南极蓝鲸开始年度迁徙", snippet=""), "杭州", [], tags
        )[0]
        == "蓝鲸 迁徙"
    )
    assert (
        news_agent.rank_news(
            "中新网", dict(title="AI 新模型发布", snippet=""), "杭州", [], tags
        )
        is None
    )
    assert not news_agent.topic_match("AI", "TRAINING")
    assert not news_agent.topic_match("蓝鲸 迁徙", "蓝鲸展览")


def test_tags_and_thumbnail_cache(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image
    import tools
    from storage import Store

    calls = []

    def web(url, *, raw=False, image=False):
        calls.append(url)
        if raw:
            return '<meta property="og:image" content="/picture.jpg"><article>深海珊瑚研究新进展。科研团队公布海底珊瑚群落的调查记录。</article>'
        assert image and url == "https://example.org/picture.jpg"
        buf = BytesIO()
        Image.new("RGB", (900, 600), "red").save(buf, format="PNG")
        return buf.getvalue()

    async def source(name):
        return [
            dict(
                title="深海珊瑚研究新进展",
                snippet="",
                url="https://example.org/news",
                published=str(date.today()),
            )
        ]

    monkeypatch.setattr(tools, "webpage", web)
    monkeypatch.setattr(news_agent, "read_feed", source)

    async def check(c, get, post, wait):
        await post(
            "discovery/config",
            enabled=True,
            content_mode="news",
            city="杭州",
            daily_searches=1,
        )
        assert (
            await c.post("discovery/tags", json={"tags": ["珊瑚", "银行卡密码"]})
        ).status_code == 400
        assert not (await get("discovery"))["interests"]
        result = await post("discovery/tags", tags=["珊瑚", "陶艺", "珊瑚"])
        assert len(result["interests"]) == 2 and not calls
        s = Store(tmp_path)
        s.db.execute("UPDATE discovery_interests SET last_seen='2020-01-01'")
        assert all(
            t["manual"] and t["status"] == "active"
            for t in (await get("discovery"))["interests"]
        )
        await post("discovery/run")
        (card,) = (await get("discovery"))["cards"]
        assert card["has_image"] and card["topic"] == "珊瑚"
        response = await c.get(f"discovery/cards/{card['id']}/cover")
        assert response.headers["content-type"] == "image/jpeg"
        assert Image.open(BytesIO(response.content)).width <= 640
        assert len(calls) == 2
        await post("discovery/clear")
        assert not s.rows("SELECT key FROM discovery_state WHERE key LIKE 'cover:%'")
        s.db.close()

    asyncio.run(scenario(tmp_path, check))
