import json
from datetime import datetime
import asyncio
import pytest
from core import hot_lists as hot, news_watch as news
from test_news_watch import NOW, TITLE, row, store_at
from jobs import Jobs


@pytest.mark.parametrize(
    "name,data,host",
    [
        (
            hot.WEIBO,
            {
                "data": {
                    "realtime": [{"word": "广告", "is_ad": 1}, {"word": "采集示例"}]
                }
            },
            "s.weibo.com",
        ),
        (
            "今日头条",
            {
                "data": [
                    {
                        "Title": "采集示例",
                        "Url": "https://www.toutiao.com/trending/12345/",
                    },
                    {"Title": "无关", "Url": "https://example.org/article/123"},
                ]
            },
            "www.toutiao.com",
        ),
        (
            "抖音热点",
            {"active_time": "2026-12-28 15:29:00", "word_list": [{"word": "采集示例"}]},
            "www.douyin.com",
        ),
        (
            "知乎热榜",
            {"data": [{"question": {"id": 123, "title": "采集示例"}}]},
            "www.zhihu.com",
        ),
        (
            "腾讯新闻",
            {
                "idlist": [
                    {
                        "newslist": [
                            {"id": "TIP123", "title": "提示"},
                            {"id": "20261228A01", "title": "采集示例"},
                        ]
                    }
                ]
            },
            "view.inews.qq.com",
        ),
        (
            hot.BILI,
            {"data": {"list": [{"title": "采集示例", "bvid": "BV1234"}]}},
            "www.bilibili.com",
        ),
    ],
)
def test_platforms(name, data, host):
    (hit,) = news.parse(name, json.dumps(data).encode())
    assert (
        hit["title"] == "采集示例"
        and hit["rank"] == 1
        and hit["url"].startswith("https://" + host + "/")
    )


def test_rank_archives_and_expiry():
    (hit,) = hot.parse(
        "网易新闻",
        '<div class="mod_hot_rank"><ul><li><a href="https://www.163.com/news/article/ABC.html">测试排行</a></li></ul></div>'.encode(),
    )
    assert hit["title"] == "测试排行"
    data = "<!-- 最后更新时间 Mon Dec 28 2026 15:00:00 GMT+0800 (China Standard Time) -->\n1. [第一条](https://s.weibo.com//weibo?q=test&band_rank=1)\n1. [老数据](https://s.weibo.com//weibo?q=x&band_rank=1)"
    (hit,) = hot.archive(hot.WEIBO, data.encode())
    assert hit["title"] == "第一条" and hit["via"] == "公开快照"
    board = {hot.WEIBO: hot.snapshot(hot.WEIBO, [hit], [], hit["asof"] + 100)}
    assert hot.fresh(board, hit["asof"] + 120)
    board[hot.WEIBO][0]["seen"] = hit["asof"] + 10801
    assert not hot.fresh(board, hit["asof"] + 10801)
    raw = f"## Highest Ranked Videos\n1. [{TITLE}](https://www.bilibili.com/video/BVabc)\n## Next\n1. [旧](https://www.bilibili.com/video/BVxxx)"
    (item,) = hot.archive(hot.BILI, raw.encode(), "2026-12-27")
    assert not news.TrendIndex({hot.BILI: [item]}).signals([row()])


def test_wire_sources():
    data = {
        "props": {
            "initialState": {
                "roll_data": [
                    {"title": "测试电报正式发布", "ctime": NOW - 20, "id": 111}
                ]
            }
        }
    }
    (hit,) = hot.parse("财联社电报", ("__NEXT_DATA__ = " + json.dumps(data)).encode())
    assert news.article("财联社电报", hit, NOW)["stamp"] == NOW - 20
    items = [
        {
            "itemId": 123,
            "templateMaterial": {
                "publishTime": (NOW - 30) * 1000,
                "widgetTitle": "测试快讯正式发布",
            },
        }
    ]
    data = {
        "newsflashCatalogData": {
            "data": {"newsflashList": {"data": {"itemList": items}}}
        }
    }
    (hit,) = hot.parse(
        "36氪快讯", ("window.initialState=" + json.dumps(data) + ";").encode()
    )
    assert news.article("36氪快讯", hit, NOW)["stamp"] == NOW - 30


def test_trending_never_confirms_or_duplicates():
    rows = [dict(title=TITLE, rank=3), dict(title=TITLE + "最新", rank=7)]
    boards = {
        name: hot.snapshot(name, rows, [dict(title=TITLE, rank=20)], NOW)
        for name in ["知乎热榜", hot.WEIBO]
    }
    event = news.merge([], row(verified=False), [])
    info = news.evaluate(event, NOW, [], boards, [])
    assert (
        not info["eligible"]
        and len(info["signals"]) == 2
        and "排名快速上升" in info["reason"]
    )
    assert news.priority(row(), news.TrendIndex(boards)) > news.priority(
        row(), news.TrendIndex({})
    )
    event["reports"][0]["verified"] = True
    assert news.evaluate(event, NOW, [], boards, [])["eligible"]
    event = news.merge([], row("杭州发生车祸多人受伤"), [])
    assert not news.evaluate(
        event,
        NOW,
        ["杭州"],
        {k: [dict(title="杭州发生车祸多人受伤", rank=1)] for k in boards},
        ["杭州"],
    )["eligible"]


def test_isolation_and_cached_ranks(tmp_path, monkeypatch):
    s = store_at(tmp_path)
    watch = news.Watch(Jobs(s))
    first = True

    async def fake(name):
        if name == hot.WEIBO:
            if first:
                return [dict(title=TITLE, rank=1)]
            raise ValueError("failed")
        return []

    monkeypatch.setattr(news, "fetch", fake)
    asyncio.run(watch.refresh())
    first = False
    asyncio.run(watch.refresh(True))
    assert news.load(s, "boards", {})[hot.WEIBO][0]["title"] == TITLE
    assert news.load(s, "checks", {})[hot.WEIBO]["error"]
    assert not news.ranked(s, NOW) and not news.deliver(s, NOW)
    s.db.close()


def test_weibo_fast_snapshot_and_failover(monkeypatch):
    raw = json.dumps(
        {
            "boards": [
                {
                    "platform": "weibo",
                    "ok": True,
                    "fetched_at": "2026-12-28T19:00:43.257678176+08:00",
                    "items": [
                        {
                            "title": "示例热榜",
                            "rank": 1,
                            "url": "https://example.org/fake",
                        },
                        {"rank": False, "title": "无效"},
                    ],
                }
            ]
        }
    ).encode()
    stamp = datetime.fromisoformat("2026-12-28T19:00:43+08:00").timestamp()
    monkeypatch.setattr(hot.time, "time", lambda: stamp + 5)

    async def fake(url):
        if url == hot.LIVE_SNAPSHOT:
            return raw
        return b"bad upstream"

    (result,) = asyncio.run(hot.fallback(hot.WEIBO, fake))
    assert result["asof"] == stamp and result["url"].startswith("https://s.weibo.com/")
    assert not hot.fresh(
        {hot.WEIBO: hot.snapshot(hot.WEIBO, [result], [], stamp + 10800)}, stamp + 10800
    )
    assert hot.weibo_history([result], stamp + 10800) and not hot.weibo_history(
        [result], stamp + 86400
    )


def test_weibo_stale_is_display_only(tmp_path, monkeypatch):
    from types import SimpleNamespace

    clock = NOW
    s = store_at(tmp_path)
    watch = news.Watch(Jobs(s))
    monkeypatch.setattr(news, "time", SimpleNamespace(time=lambda: clock))

    async def fetch(name):
        if name != hot.WEIBO:
            return []
        return [
            dict(
                title=TITLE,
                rank=1,
                asof=NOW - 11000,
                via="公开快照",
                url="https://s.weibo.com/weibo?q=test",
            )
        ]

    monkeypatch.setattr(news, "fetch", fetch)
    asyncio.run(watch.refresh())
    assert not news.load(s, "boards", {})
    assert news.load(s, "weibo_history", [])[0]["asof"] == NOW - 11000
    assert not news.deliver(s, NOW)
    s.db.close()
