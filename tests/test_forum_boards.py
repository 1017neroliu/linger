import asyncio
import json
from datetime import datetime, timezone, timedelta

import httpx
from core import forum_boards as forums, hot_lists, news_watch as news


def test_direct_forums():
    topics = [
        dict(
            id=9,
            title="演示标题",
            replies=15,
            reply_count=12,
            views=32,
            content="不可保留正文",
        ),
        dict(id=9, title="重复"),
        dict(id="123/abc", title="错误链接"),
        dict(id=10, title="置顶", pinned=True),
    ]
    (v,) = news.parse(forums.V2EX, json.dumps(topics).encode())
    assert (
        v["url"] == "https://www.v2ex.com/t/9"
        and v["replies"] == 15
        and "content" not in v
    )
    (linux_topic,) = news.parse(
        forums.LINUX, json.dumps({"topic_list": {"topics": topics}}).encode()
    )
    assert (
        linux_topic["url"] == "https://linux.do/t/topic/9"
        and linux_topic["views"] == 32
        and linux_topic["replies"] == 12
    )
    assert all(news.SOURCES[name][1] == 600 for name in forums.BOARDS)


def test_rss_fallback(monkeypatch):
    async def fetch(url):
        if url == forums.LINUX_RSS:
            return json.dumps(
                dict(
                    status="ok",
                    feed=dict(url="https://linux.do/top.rss?period=daily"),
                    items=[
                        dict(title="技术周刊", link="https://linux.do/t/topic/123/"),
                        dict(title="非本站", link="https://example.org/t/topic/5"),
                    ],
                )
            ).encode()
        raise httpx.ConnectError("暂时不可用")

    monkeypatch.setattr(news, "download", fetch)
    (result,) = asyncio.run(news.fetch(forums.LINUX))
    assert result["title"] == "技术周刊" and "RSS" in result["via"]


def test_node_channel_and_snapshot():
    now = datetime.now(timezone.utc)

    def post(ident, replies, age=0, domain="www.nodeseek.com"):
        return f'<div class="tgme_widget_message"><time datetime="{(now-timedelta(hours=age)).isoformat()}"></time><div class="tgme_widget_message_text"><a href="https://{domain}/post-{ident}-1">话题 {ident}</a><blockquote>技术 · 回复 {replies} · 浏览 1,204</blockquote></div></div>'

    rows = news.parse(
        forums.NODE,
        (
            post(1, 100, 25)
            + post(2, 11)
            + post(3, 9)
            + post(2, 12)
            + post(4, 23, 0, "evil.example")
        ).encode(),
    )
    assert [r["replies"] for r in rows] == [12, 9]
    old = [dict(rows[0], title="旧标题", rank=12)]
    board = hot_lists.snapshot(forums.NODE, rows, old, now.timestamp())
    assert board[0]["rise"] == 11 and board[0]["views"] == 1204
    assert not hot_lists.fresh({forums.NODE: board}, now.timestamp() + 1801)


def test_forum_heat_does_not_verify():
    title = "杭州警方通报交通事故多人受伤"
    boards = {name: [dict(title=title, rank=1)] for name in forums.BOARDS}
    e = news.merge(
        [],
        dict(
            title=title,
            source="媒体",
            url="https://example.org",
            stamp=100,
            timed=True,
            verified=False,
        ),
        [],
    )
    result = news.evaluate(e, 101, [], boards, [])
    assert len(result["signals"]) == 3 and not result["eligible"]
