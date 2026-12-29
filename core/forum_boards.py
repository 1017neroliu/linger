"""公开论坛热帖。只保留排行、标题、原帖地址及公开互动计数。"""

import json
import re
import time
from datetime import datetime

from bs4 import BeautifulSoup

LINUX = "LINUX DO"
V2EX = "V2EX"
NODE = "NodeSeek"
BOARDS = {
    LINUX: ("https://linux.do/top.json?period=daily", 600),
    V2EX: ("https://www.v2ex.com/api/topics/hot.json", 600),
    NODE: ("https://t.me/s/NodeSeek_Hot", 600),
}
LINUX_RSS = "https://api.rss2json.com/v1/api.json?rss_url=https%3A%2F%2Flinux.do%2Ftop.rss%3Fperiod%3Ddaily"


def parse(name: str, data: bytes, *, rss=False) -> list[dict]:
    rows = []
    seen = set()

    def add(title, url, via, replies=None, views=None, posted=None):
        if url in seen or not isinstance(title, str):
            return
        title = " ".join(title.split())[:160]
        if not title or not title.isprintable():
            return
        seen.add(url)
        row = dict(title=title, url=url, via=via)
        for key, value in [("replies", replies), ("views", views), ("posted", posted)]:
            if type(value) in (int, float) and 0 <= value < 10**12:
                row[key] = value
        rows.append(row)

    if name == NODE:
        soup = BeautifulSoup(data, "html.parser", from_encoding="utf-8")
        now = time.time()
        for message in reversed(soup.select(".tgme_widget_message")):
            body = message.select_one(".tgme_widget_message_text")
            clock = message.select_one("time[datetime]")
            if not body or not clock:
                continue
            try:
                posted = datetime.fromisoformat(
                    clock["datetime"].replace("Z", "+00:00")
                ).timestamp()
            except (ValueError, OverflowError):
                continue
            if not 0 <= now - posted < 86400:
                continue
            link = body.select_one("a[href]")
            counts = body.select_one("blockquote")
            if not link or not counts:
                continue
            match = re.fullmatch(
                r"https://www\.nodeseek\.com/post-([0-9]+)-[0-9]+", link["href"]
            )
            stats = re.search(
                r"回复\s*([0-9][0-9,]{0,14})\s*·\s*浏览\s*([0-9][0-9,]{0,14})",
                counts.get_text(strip=True),
            )
            if not match or not stats:
                continue
            replies, views = (int(v.replace(",", "")) for v in stats.groups())
            add(
                link.get_text(" ", strip=True),
                f"https://www.nodeseek.com/post-{match[1]}-1",
                "公开热帖频道 · 按回复数排序",
                replies,
                views,
                posted,
            )
        rows.sort(key=lambda r: (r["replies"], r["views"], r["posted"]), reverse=True)
    else:
        obj = json.loads(data)
        if rss:
            if (
                obj.get("status") != "ok"
                or obj["feed"]["url"] != "https://linux.do/top.rss?period=daily"
            ):
                return []
            for item in obj["items"]:
                if re.fullmatch(
                    r"https://linux\.do/t/topic/[0-9]+/?", item.get("link", "")
                ):
                    add(
                        item.get("title"),
                        item["link"].rstrip("/"),
                        "每日热门 RSS · RSS2JSON 转载",
                    )
        else:
            items = obj if name == V2EX else obj["topic_list"]["topics"]
            for item in items:
                ident = item.get("id")
                if (
                    not re.fullmatch(r"[1-9][0-9]{0,17}", str(ident))
                    or item.get("pinned")
                    or item.get("visible") is False
                ):
                    continue
                if name == V2EX:
                    add(
                        item.get("title"),
                        f"https://www.v2ex.com/t/{ident}",
                        "官方热帖",
                        item.get("replies"),
                    )
                else:
                    add(
                        item.get("title"),
                        f"https://linux.do/t/topic/{ident}",
                        "官方每日热门",
                        item.get("reply_count"),
                        item.get("views"),
                    )
    return [dict(row, rank=i) for i, row in enumerate(rows[:50], 1)]
