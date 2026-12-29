"""公开榜单是热度线索，不能作为核实事件的媒体证据。"""

import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup
import httpx
import news_agent
from core import forum_boards

WEIBO = "微博热搜"
BILI = "B站热门"
LIVE_SNAPSHOT = "https://solarhell.github.io/hot-search-crawler/latest.json"
SNAPSHOT = "https://raw.githubusercontent.com/justjavac/weibo-trending-hot-search/master/README.md"
ARCHIVE = "https://raw.githubusercontent.com/rip-tyang/trend-archive/main/archive/Bilibili/{}/README.md"
BOARDS = {
    WEIBO: ("https://weibo.com/ajax/side/hotSearch", 600),
    "今日头条": ("https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc", 600),
    "抖音热点": ("https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/", 600),
    "知乎热榜": (
        "https://www.zhihu.com/api/v4/creators/rank/hot?domain=0&limit=50",
        600,
    ),
    "腾讯新闻": ("https://r.inews.qq.com/gw/event/hot_ranking_list?page_size=50", 600),
    "网易新闻": ("https://news.163.com/", 600),
    BILI: ("https://api.bilibili.com/x/web-interface/popular?ps=30&pn=1", 3600),
}
BOARDS.update(forum_boards.BOARDS)
FALLBACKS = {WEIBO, BILI, forum_boards.LINUX}
PLATFORMS = {news_agent.TRENDING, *BOARDS}
WIRES = {
    "财联社电报": ("https://m.cls.cn/telegraph", 300),
    "36氪快讯": ("https://www.36kr.com/newsflashes", 600),
}
CN = timezone(timedelta(hours=8))


def wire(name, data):
    raw = data.decode("utf-8")
    key = "__NEXT_DATA__" if name == "财联社电报" else "window.initialState"
    match = re.search(re.escape(key) + r"\s*=\s*\{", raw)
    if not match:
        return []
    payload = json.JSONDecoder().raw_decode(raw, match.end() - 1)[0]
    if name == "财联社电报":
        rows = payload["props"]["initialState"]["roll_data"]
        return [
            dict(
                title=r["title"],
                url=f"https://m.cls.cn/share/article/{r['id']}",
                published=datetime.fromtimestamp(int(r["ctime"])).isoformat(),
            )
            for r in rows[:50]
            if not r.get("is_ad") and r.get("title") and str(r.get("id")).isdigit()
        ]
    items = payload["newsflashCatalogData"]["data"]["newsflashList"]["data"]["itemList"]
    return [
        dict(
            title=r["templateMaterial"]["widgetTitle"],
            url=f"https://www.36kr.com/newsflashes/{r['itemId']}",
            published=datetime.fromtimestamp(
                int(r["templateMaterial"]["publishTime"]) / 1000
            ).isoformat(),
        )
        for r in items[:50]
        if str(r.get("itemId")).isdigit()
        and r.get("templateMaterial", {}).get("publishTime")
    ]


def parse(name, data):
    if name in forum_boards.BOARDS:
        return forum_boards.parse(name, data)
    if name in WIRES:
        return wire(name, data)
    rows = []
    seen = set()

    def add(title, url, rank=None, **meta):
        if not isinstance(title, str):
            return
        title = " ".join(title.split())[:160]
        if not title or title in seen or len(rows) >= 50:
            return
        seen.add(title)
        rows.append(dict(title=title, url=url, rank=rank or len(rows) + 1, **meta))

    if name == "网易新闻":
        soup = BeautifulSoup(data, "html.parser")
        for a in soup.select(".mod_hot_rank li a[href]"):
            if re.fullmatch(
                r"https://www\.163\.com/(?:[\w-]+/)+(?:[A-Za-z0-9_-]+)\.html", a["href"]
            ):
                add(a.get_text(strip=True), a["href"])
        return rows
    obj = json.loads(data)
    if name == WEIBO:
        for r in obj["data"]["realtime"]:
            if r.get("is_ad") or r.get("is_abtest"):
                continue
            title = r.get("word") or r.get("note")
            if title:
                add(title, "https://s.weibo.com/weibo?q=" + quote("#" + title + "#"))
    elif name == "今日头条":
        for r in obj["data"]:
            url = urlsplit(r.get("Url", ""))
            if url.hostname == "www.toutiao.com" and re.fullmatch(
                r"/(trending|article)/\d+/?", url.path
            ):
                add(r.get("Title"), "https://www.toutiao.com" + url.path)
    elif name == "抖音热点":
        stamp = (
            datetime.fromisoformat(obj["active_time"]).replace(tzinfo=CN).timestamp()
        )
        for r in obj["word_list"]:
            add(
                r["word"],
                "https://www.douyin.com/search/" + quote(r["word"], safe=""),
                asof=stamp,
            )
    elif name == "知乎热榜":
        for r in obj["data"]:
            q = r["question"]
            if str(q.get("id")).isdigit():
                add(q["title"], "https://www.zhihu.com/question/" + str(q["id"]))
    elif name == "腾讯新闻":
        for r in obj["idlist"][0]["newslist"]:
            if re.fullmatch(r"\d{8}[A-Z0-9]+", r.get("id", "")):
                add(r["title"], "https://view.inews.qq.com/a/" + r["id"])
    elif name == BILI:
        for r in obj["data"]["list"]:
            if re.fullmatch("BV[a-zA-Z0-9]+", r.get("bvid", "")):
                add(r["title"], "https://www.bilibili.com/video/" + r["bvid"])
    return rows


def archive(name, data, day=None):
    raw = data.decode("utf-8")
    rows = []
    if name == WEIBO:
        match = re.search(r"最后更新时间 (.+?) GMT([+-]\d{4})", raw)
        if not match:
            return []
        stamp = parsedate_to_datetime(match[1] + " " + match[2]).timestamp()
        for title, rank in re.findall(
            r"^\d+\. \[(.+?)\]\(https://s\.weibo\.com/[^\n]*?band_rank=(\d+)", raw, re.M
        ):
            if int(rank) <= len(rows):
                break
            if 1 <= int(rank) <= 50:
                rows.append(
                    dict(
                        title=title[:160],
                        rank=int(rank),
                        url="https://s.weibo.com/weibo?q=" + quote("#" + title + "#"),
                        asof=stamp,
                        via="公开快照",
                    )
                )
    else:
        for title, bvid in re.findall(
            r"^\d+\. \[(.+?)\]\(https://www\.bilibili\.com/video/(BV[a-zA-Z0-9]+)\)",
            raw.split("## Highest Ranked Videos", 1)[-1].split("\n## ")[0],
            re.M,
        )[:50]:
            rows.append(
                dict(
                    title=title[:160],
                    rank=len(rows) + 1,
                    url="https://www.bilibili.com/video/" + bvid,
                    via="日榜归档",
                    day=day,
                )
            )
    return rows


def weibo_live(data: bytes) -> list[dict]:
    boards = json.loads(data)["boards"]
    board = next(
        (b for b in boards if b.get("platform") == "weibo" and b.get("ok") is True),
        None,
    )
    if not board:
        return []
    # 来源时间带纳秒和时区。Python 3.10 的 fromisoformat 只接受 3 或 6 位小数。
    raw = re.sub(r"\.\d+(?=[+-]|Z$)", "", board["fetched_at"])
    moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        return []
    rows = {}
    for item in board["items"]:
        rank, title = item.get("rank"), item.get("title")
        if type(rank) is not int or not 1 <= rank <= 50 or not isinstance(title, str):
            continue
        title = " ".join(title.split())[:160]
        if title and title.isprintable():
            rows[rank] = dict(
                rank=rank,
                title=title,
                asof=moment.timestamp(),
                via="微博公开快照 · Solarhell",
                url="https://s.weibo.com/weibo?q=" + quote("#" + title + "#", safe=""),
            )
    return [rows[k] for k in sorted(rows)]


def source_time(rows):
    return rows[0].get("asof") or rows[0]["seen"]


def weibo_history(rows, now):
    # 仅供界面回看，不加入实时榜单、排序或推送。
    return rows if rows and 0 <= now - source_time(rows) < 86400 else []


async def fallback(name, download):
    if name == forum_boards.LINUX:
        return forum_boards.parse(
            name, await download(forum_boards.LINUX_RSS), rss=True
        )
    if name == WEIBO:

        async def read(url):
            data = await download(url)
            return weibo_live(data) if url == LIVE_SNAPSHOT else archive(name, data)

        candidates = await asyncio.gather(
            read(LIVE_SNAPSHOT), read(SNAPSHOT), return_exceptions=True
        )
        now = time.time()
        valid = [r for r in candidates if isinstance(r, list) and weibo_history(r, now)]
        return max(valid, key=source_time, default=[])
    today = datetime.now(CN).date()
    for day in (today, today - timedelta(days=1)):
        try:
            rows = archive(name, await download(ARCHIVE.format(day)), str(day))
            if rows:
                return rows
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
    return []


def fresh(boards, now):
    return {
        name: rows
        for name, rows in boards.items()
        if name in PLATFORMS
        and rows
        and 0 <= now - rows[0]["seen"] < (7200 if name == BILI else 1800)
        and (not rows[0].get("asof") or 0 <= now - rows[0]["asof"] < 10800)
    }


def snapshot(name, rows, old, now):
    if not rows:
        return []
    forum = name in forum_boards.BOARDS
    previous = {
        r["url" if forum else "title"]: r["rank"]
        for r in old
        if not forum or r.get("via") == rows[0].get("via")
    }
    result = []
    for r in rows[:50]:
        title = r["title"]
        rank = r["rank"]
        if not isinstance(rank, int) or not 1 <= rank <= 50:
            continue
        url = r.get("url") or "https://www.baidu.com/s?wd=" + quote(title)
        result.append(
            dict(
                title=title,
                url=url,
                rank=rank,
                seen=now,
                via=r.get("via", "直连"),
                asof=r.get("asof"),
                day=r.get("day"),
                rise=previous.get(url if forum else title, rank) - rank,
                **{k: r[k] for k in ("replies", "views", "posted") if k in r},
            )
        )
    return result
