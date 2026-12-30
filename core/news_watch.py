"""公开新闻轮询与突发事件提醒。独立于每日个性化搜索，不发送用户信息。"""

import asyncio
import hashlib
from functools import lru_cache
import html
import json
import re
import time
from typing import Literal
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from fastapi import HTTPException
import httpx
from pydantic import BaseModel, Field

import discovery
import news_agent
from core import hot_lists, notification_policy as policy

SOURCES = {
    **hot_lists.BOARDS,
    **hot_lists.WIRES,
    "澎湃时事": ("https://www.thepaper.cn/channel_25950", 300),
    "澎湃要闻": ("https://www.thepaper.cn/", 300),
    "中新网滚动": ("https://www.chinanews.com.cn/scroll-news/news1.html", 300),
    news_agent.TRENDING: (news_agent.INDEX[news_agent.TRENDING], 600),
    "央视网": ("https://news.cctv.com/", 1800),
    "杭州网": ("https://hznews.hangzhou.com.cn/", 1800),
    "浙江在线": ("https://zjnews.zjol.com.cn/", 1800),
    news_agent.SHANGHAI: (news_agent.INDEX[news_agent.SHANGHAI], 1800),
    "IT之家": (news_agent.FEEDS["IT之家"][0], 1800),
    "BBC中文": (news_agent.FEEDS["BBC中文"][0], 1800),
}
URGENT_TTL = 3 * 3600
THRESHOLD = 85
KIND = {
    "交通事故": r"交通事故|车祸|撞人|冲撞|撞向|撞上行人|撞行人|连环相撞|追尾",
    "火灾": r"火灾|突发大火|起火|火情",
    "爆炸": r"爆炸|爆燃",
    "地震": r"地震",
    "灾害预警": r"暴雨|台风|海啸|山洪|洪水|泥石流|龙卷风",
    "公共安全": r"坍塌|垮塌|重大事故|持刀伤人|袭击行人|列车脱轨|坠机|客机失事",
    "国际冲突": r"空袭|军事打击|精确打击|开战|宣战",
    "重大政策": r"国务院|全国人大|央行|财政部|国家卫健委",
}
IMPACT = re.compile(
    r"多人(?:受伤|伤亡|死亡|遇难|被困|重伤)|伤势较重|重大伤亡|(?:[2-9]|[1-9]\d+|[二三四五六七八九十两])\s*(?:人|名)(?:死亡|受伤|遇难|重伤|失联|被困)|[1-9]\d*死\d+伤|红色预警|紧急疏散|一级应急响应|[6-9](?:\.\d)?级地震|坠机|客机失事|宣战|发动(?:了)?(?:军事|精确)?打击|宣布(?:全面)?(?:降准|降息|加息)|全国紧急"
)
OFFICIAL = re.compile(
    r"(?:交警|公安|警方|消防|应急管理|地震台网|气象台|官方|指挥部|应急部门|气象局|国务院|央行).{0,10}(?:通报|发布|确认|测定|预警)|警情通报"
)
EXCLUDE = re.compile(
    r"网传|谣言|辟谣|不实|演练|模拟|假消息|未经证实|疑似|传言|回顾|周年|纪念|赔偿|判决|宣判|追责|调查报告|警示教育|将举行|或将|曾发生|谴责|否认|去年|往年|旧闻|无人员伤亡|无人伤亡|误报|解除预警|漫画|盘点"
)
CITIES = "北京 上海 天津 重庆 广州 深圳 杭州 南京 苏州 宁波 温州 嘉兴 绍兴 湖州 金华 台州 丽水 舟山 衢州 无锡 常州 南通 徐州 扬州 合肥 济南 青岛 西安 郑州 武汉 长沙 成都 昆明 福州 厦门 哈尔滨 长春 沈阳 大连 太原 兰州 南昌 贵阳 南宁 海口 石家庄 乌鲁木齐 西宁 银川 拉萨 呼和浩特 香港 澳门 台北".split()


class Settings(BaseModel):
    enabled: bool = False
    alerts: bool = True
    desktop: bool = False
    cities: list[str] = Field(default_factory=list, max_length=8)


def load(store, key, default):
    return json.loads(
        discovery.state_get(store, "news_watch_" + key, json.dumps(default))
    )


def save(store, key, value):
    discovery.state_set(
        store, "news_watch_" + key, json.dumps(value, ensure_ascii=False)
    )


def settings(store):
    return Settings.model_validate(load(store, "settings", {}))


def running(store):
    return (
        settings(store).enabled
        and discovery.config(store)["enabled"]
        and discovery.content_mode(store) != "personal"
    )


def locations(store):
    city = news_agent.city_name(discovery.config(store)["city"])
    return list(dict.fromkeys(filter(None, [city, *settings(store).cities])))


def parse(name, data):
    if name in hot_lists.BOARDS or name in hot_lists.WIRES:
        return hot_lists.parse(name, data)
    if name in (news_agent.TRENDING, news_agent.SHANGHAI):
        return news_agent.parse_index(name, data)
    if name in news_agent.FEEDS:
        return news_agent.parse_feed(name, data)
    soup = BeautifulSoup(data, "html.parser", from_encoding="utf-8")
    if name.startswith("澎湃"):
        obj = json.loads(soup.find(id="__NEXT_DATA__").string)["props"]["pageProps"]

        def articles(node):
            if isinstance(node, list):
                for item in node:
                    yield from articles(item)
            if isinstance(node, dict):
                if (
                    node.get("publishTime")
                    and node.get("name")
                    and str(node.get("contId", "")).isdigit()
                ):
                    yield dict(
                        title=node["name"],
                        published=node["publishTime"],
                        url="https://www.thepaper.cn/newsDetail_forward_"
                        + str(node["contId"]),
                    )
                else:
                    for item in node.values():
                        yield from articles(item)

        return list(articles(obj))[:100]
    result = []
    for link in soup.select(".dd_bt a[href]" if name == "中新网滚动" else "a[href]"):
        title = link.get_text(" ", strip=True).lstrip(" ·")
        url = urljoin(SOURCES[name][0], link["href"])
        if len(title) < 8 or len(title) > 150:
            continue
        if name == "中新网滚动":
            clock = link.find_parent("li").select_one(".dd_time")
            year = re.search(r"/(20\d\d)/", url)
            if not clock or not year:
                continue
            stamp = year[1] + "-" + clock.get_text(strip=True)
        else:
            day = re.search(
                r"/(20\d\d)[-/]?(\d\d)/(\d\d)/|/t(20\d\d)(\d\d)(\d\d)_", url
            )
            if not day:
                continue
            stamp = "-".join(filter(None, day.groups()))
        result.append(dict(title=title, url=url, published=stamp))
    return result[:120]


async def download(url):
    async with httpx.AsyncClient(timeout=9, follow_redirects=False) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 1500000:
                    raise ValueError("来源过大")
    return bytes(data)


async def fetch(name):
    if name == news_agent.SHANGHAI:
        return await news_agent.read_feed(name)
    try:
        timeout = 4 if name in hot_lists.FALLBACKS else 11
        data = await asyncio.wait_for(download(SOURCES[name][0]), timeout)
        rows = await asyncio.to_thread(parse, name, data)
        if rows or name not in hot_lists.FALLBACKS:
            return rows
    except (httpx.HTTPError, asyncio.TimeoutError, KeyError, ValueError, TypeError):
        if name not in hot_lists.FALLBACKS:
            raise
    return await hot_lists.fallback(name, download)


def article(name, row, now):
    try:
        url = discovery._clean_url(row["url"])
        addr = urlsplit(url)
        if (
            not url.startswith("https://")
            or not url.isprintable()
            or any(c in url for c in "<>\\")
        ):
            return None
        if addr.netloc != (
            news_agent.FEEDS[name][1]
            if name in news_agent.FEEDS
            else urlsplit(SOURCES[name][0]).netloc
        ) or not addr.path.strip("/"):
            return None
        title = " ".join(row["title"].split())[:150]
        if len(title) < 6 or not title.isprintable():
            return None
        raw = row.get("published_at") or row["published"]
        stamp = datetime.fromisoformat(raw).timestamp()
        if not 0 <= now - stamp < 48 * 3600:
            return None
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None
    source = "澎湃新闻" if name.startswith("澎湃") else name
    return dict(
        title=title,
        url=url,
        source=source,
        stamp=stamp,
        timed=len(raw) > 10,
        verified=False,
    )


@lru_cache(maxsize=2048)
def grams(s):
    s = re.sub(r"[^\w]", "", s.lower())
    return {s[i : i + 2] for i in range(len(s) - 1)}


def overlap(a, b):
    x, y = grams(a), grams(b)
    return len(x & y) / max(1, min(len(x), len(y)))


def classify(title, cities):
    kind = next((k for k, pat in KIND.items() if re.search(pat, title)), "")
    place = next((c for c in [*cities, *CITIES] if c in title), "")
    if not place:
        m = re.search(
            r"([\u4e00-\u9fff]{2,5})(?:市|县|区)(?:交警|公安|发生|突发|警方)", title
        )
        if m:
            place = m[1]
    category = "社会"
    if kind == "国际冲突" or re.search(
        "国际|美国|日本|俄罗斯|外交|联合国|欧洲|以色列|古巴|伊朗", title
    ):
        category = "国际"
    elif re.search("科技|芯片|人工智能|机器人|航天|大模型|AI|手机|计算机", title):
        category = "科技"
    elif re.search("财经|经济|股市|金融|央行|利率|关税|银行|证券|市场", title):
        category = "财经"
    return kind, place, category


def related(event, item, kind, place):
    if event["place"] and place and event["place"] != place:
        return False
    if kind and event["kind"] and kind != event["kind"]:
        return False
    for old in event["reports"]:
        if abs(old["stamp"] - item["stamp"]) > 8 * 3600:
            continue
        if overlap(old["title"], item["title"]) >= 0.57:
            return True
        if (
            kind
            and kind == event["kind"]
            and place
            and place == event["place"]
            and abs(old["stamp"] - item["stamp"]) <= 2 * 3600
        ):
            if len(grams(old["title"]) & grams(item["title"]) - grams(place)) >= 2:
                return True
    return False


def merge(events, item, cities):
    kind, place, category = classify(item["title"], cities)
    if item["source"] == "IT之家":
        category = "科技"
    elif item["source"] == "财联社电报":
        category = "财经"
    elif item["source"] == "36氪快讯" and category == "社会":
        category = "科技"
    event = next((e for e in events if related(e, item, kind, place)), None)
    if not event:
        event = dict(
            id=hashlib.sha256(item["url"].encode()).hexdigest()[:20],
            kind=kind,
            place=place,
            category=category,
            reports=[],
            sent=0,
            mode="normal",
        )
        events.append(event)
    event["reports"] = sorted(
        [*event["reports"], item], key=lambda r: r["stamp"], reverse=True
    )[:8]
    event["kind"] = event["kind"] or kind
    event["place"] = event["place"] or place
    return event


class TrendIndex:
    """一次构建标题倒排表，只比较有共同词组的标题。"""

    def __init__(self, boards):
        self.by_word = {}
        for name, rows in boards.items():
            for row in rows:
                if row.get("day") or len(row["title"]) < 5:
                    continue
                for word in grams(row["title"]):
                    self.by_word.setdefault(word, []).append((name, row))

    def signals(self, reports):
        matched = {}
        for r in reports:
            seen = set()
            for word in grams(r["title"]):
                for name, row in self.by_word.get(word, ()):
                    key = (name, row["rank"])
                    if (
                        key in seen
                        or name in matched
                        and matched[name]["rank"] <= row["rank"]
                    ):
                        continue
                    seen.add(key)
                    if overlap(r["title"], row["title"]) >= 0.52:
                        matched[name] = dict(platform=name, **row)
        return sorted(matched.values(), key=lambda x: (x["rank"], x["platform"]))


def priority(row, boards):
    matching = boards.signals([row])
    return (
        bool(OFFICIAL.search(row["title"])) * 4
        + bool(IMPACT.search(row["title"])) * 3
        + sum(1 + (t["rank"] <= 10) + (t.get("rise", 0) >= 10) for t in matching)
    )


def evaluate(event, now, cities, trends, topics):
    reports = event["reports"]
    fresh = [
        r
        for r in reports
        if r["timed"]
        and 0 <= now - r["stamp"] <= URGENT_TTL
        and not EXCLUDE.search(r["title"])
    ]
    confirmed = [r for r in fresh if r["verified"]]
    official = next((r for r in confirmed if OFFICIAL.search(r["title"])), None)
    lead = official or (confirmed or reports)[0]
    local = event["place"] in cities or any(
        r["source"] == news_agent.CITY_SOURCES.get(c)
        or (r["source"] == "杭州网" and c == "杭州")
        for c in cities
        for r in reports
    )
    # 同一平台只计一次。旧的单榜数据兼容为百度榜，归档只供浏览。
    if isinstance(trends, list):
        trends = {
            news_agent.TRENDING: [
                dict(title=t, rank=i + 1) for i, t in enumerate(trends)
            ]
        }
    if not isinstance(trends, TrendIndex):
        trends = TrendIndex(trends)
    signals = trends.signals(reports)
    hot = bool(signals)
    interest = any(news_agent.topic_match(topic, lead["title"]) for topic in topics)
    multi = len({r["source"] for r in confirmed}) >= 2
    impact = bool(event["kind"] and any(IMPACT.search(r["title"]) for r in confirmed))
    reasons = []
    score = 0
    for condition, value, reason in [
        (impact, 45, "重大影响"),
        (official, 30, "已核对通报报道"),
        (multi, 25, "多个媒体来源"),
        (fresh, 15, "三小时内"),
        (hot, 6, "热搜关联"),
        (len(signals) >= 2, 5, "多平台关注"),
        (any(t["rank"] <= 10 for t in signals), 3, "进入前十"),
        (any(t.get("rise", 0) >= 10 for t in signals), 3, "排名快速上升"),
        (local, 10, "关注城市"),
        (interest, 12, "兴趣匹配"),
        (event["mode"] == "follow", 10, "持续关注"),
    ]:
        if condition:
            score += value
            reasons.append(reason)
    score = min(score, 100)
    eligible = bool(
        impact
        and (official or multi)
        and score >= THRESHOLD
        and event["mode"] != "mute"
        and not EXCLUDE.search(reports[0]["title"])
    )
    return dict(
        title=lead["title"],
        url=lead["url"],
        score=score,
        reason=" · ".join(reasons),
        local=local,
        hot=hot,
        signals=signals,
        eligible=eligible,
        stamp=lead["stamp"],
    )


def interests(store):
    if discovery.content_mode(store) == "news" or not running(store):
        return []
    return [row["topic"] for row in discovery.active_interests(store)]


async def verify(row):
    try:
        text = await asyncio.wait_for(discovery.fetch_page(row["url"]), 10)
        def compact(s):
            return re.sub(r"[\W_]+", "", s)
        return bool(text and compact(row["title"]) in compact(text[:2000]))
    except (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError):
        return False


def recent_event(event, now):
    hours = 48 if event["category"] == "科技" else 24
    return 0 <= now - event["reports"][0]["stamp"] < hours * 3600


def integrate(events, items, cities, now):
    events = [e for e in events if recent_event(e, now)]
    known = {r["url"] for e in events for r in e["reports"]}
    for row in items:
        if row["url"] not in known:
            merge(events, row, cities)
            known.add(row["url"])
    return sorted(
        (e for e in events if recent_event(e, now)),
        key=lambda e: (
            bool(e["sent"] or e["mode"] != "normal"),
            e["reports"][0]["stamp"],
        ),
        reverse=True,
    )[:500]


def ranked(store, now):
    cities = locations(store)
    trends = TrendIndex(hot_lists.fresh(load(store, "boards", {}), now))
    topics = interests(store)
    rows = []
    for event in load(store, "events", []):
        if not recent_event(event, now):
            continue
        detail = evaluate(event, now, cities, trends, topics)
        rows.append(dict(event, **detail))
    return sorted(
        rows,
        key=lambda e: (e["eligible"], e["mode"] == "follow", e["score"], e["stamp"]),
        reverse=True,
    )


def deliver(store, now):
    """入箱、去重和摘要额度作为一次事务提交，网页与桌面不会各消费一次。"""
    if not running(store) or not settings(store).alerts:
        return None
    db = store.db
    if policy.delivery(policy.state(db), now) != "all":
        return None
    if now - float(load(store, "last_alert", 0)) < 1800:
        return None
    candidates = ranked(store, now)
    pick = None
    for row in candidates:
        if not row["eligible"]:
            continue
        if row["sent"]:
            if (
                row["mode"] != "follow"
                or now - row["sent"] < 3600
                or row.get("updated_alert")
            ):
                continue
            update = next(
                (
                    r
                    for r in row["reports"]
                    if r["verified"]
                    and r["stamp"] > row["sent"]
                    and re.search(
                        "最新通报|再次通报|续报|伤亡人数升至|搜救结束|恢复通行|解除警报",
                        r["title"],
                    )
                ),
                None,
            )
            if not update:
                continue
            row.update(title=update["title"], url=update["url"])
        pick = row
        break
    if not pick:
        return None
    with db:
        db.execute("BEGIN IMMEDIATE")
        rhythm = policy.state(db)
        if policy.delivery(rhythm, now) != "all":
            return None
        events = load(store, "events", [])
        target = next((e for e in events if e["id"] == pick["id"]), None)
        if not target or target["sent"] != pick["sent"] or target["mode"] == "mute":
            return None
        if db.execute(
            "SELECT 1 FROM activity_items WHERE kind='提醒' AND seen=0 AND later<=? AND announced=0 LIMIT 1",
            (now,),
        ).fetchone():
            return None
        title = pick["title"]
        target["updated_alert"] = bool(target["sent"])
        target["sent"] = now
        sources = [
            r
            for r in pick["reports"]
            if r["verified"] and not EXCLUDE.search(r["title"])
        ]
        body = (
            title
            + "\n\n"
            + "\n".join(
                f"[{r['source']} · {datetime.fromtimestamp(r['stamp']):%m-%d %H:%M}]({r['url']})"
                for r in sources[:4]
            )
            + "\n\n提醒依据 · "
            + pick["reason"]
        )
        item = store.notify(None, "重要新闻", title, body)
        db.execute("UPDATE activity_items SET announced=1 WHERE id=?", (item,))
        save(store, "events", events)
        save(store, "last_alert", now)
        moment = datetime.fromtimestamp(now)
        day = moment.date().isoformat()
        n = rhythm["count"] if day == rhythm["day"] else 0
        db.execute("UPDATE rhythm SET count=?,last=?,day=?", (n + 1, now, day))
        policy.record(db, moment, [dict(kind="重要新闻", amount=1)])
        store.audit(
            None,
            "主动推送",
            json.dumps(
                dict(
                    kind="重要新闻",
                    trigger="公开资讯监测",
                    item=item,
                    event=pick["id"],
                    score=pick["score"],
                    reason=pick["reason"],
                    sources=[r["url"] for r in sources],
                    platforms=[t["platform"] for t in pick["signals"]],
                    mids=[],
                ),
                ensure_ascii=False,
            ),
        )
    return dict(content=title, item=item, event=pick["id"])


async def desktop(title):
    proc = await asyncio.create_subprocess_exec(
        "notify-send",
        "--app-name=Linger",
        "--urgency=normal",
        "--expire-time=10000",
        "--",
        "灵儿 · 重要新闻",
        html.escape(title),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        return await asyncio.wait_for(proc.wait(), 5) == 0
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return False


class Watch:
    def __init__(self, jobs):
        self.jobs = jobs
        self.store = jobs.store
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.revision = 0
        self.next_delivery = 0

    async def refresh(self, force=False):
        if self.lock.locked() or not running(self.store):
            return
        async with self.lock:
            store = self.store
            now = time.time()
            revision = self.revision
            checks = load(store, "checks", {})
            due = [
                name
                for name, (_, seconds) in SOURCES.items()
                if force or now - checks.get(name, {}).get("time", 0) >= seconds
            ]
            if not due:
                return
            slots = asyncio.Semaphore(6)

            async def collect(name):
                async with slots:
                    return await asyncio.wait_for(fetch(name), 17)

            responses = await asyncio.gather(
                *(collect(name) for name in due),
                return_exceptions=True,
            )
            if not running(store) or revision != self.revision:
                return
            now = time.time()
            articles = []
            prior = load(store, "boards", {})
            boards = hot_lists.fresh(prior, now)
            saved = hot_lists.weibo_history(
                load(store, "weibo_history", []) or prior.get(hot_lists.WEIBO, []), now
            )
            for name, rows in zip(due, responses):
                error = type(rows).__name__ if isinstance(rows, Exception) else ""
                if error:
                    rows = []
                if name in hot_lists.PLATFORMS:
                    latest = hot_lists.snapshot(name, rows, boards.get(name, []), now)
                    if name == hot_lists.WEIBO and latest:
                        candidate = hot_lists.weibo_history(latest, now)
                        if candidate and (
                            not saved
                            or hot_lists.source_time(candidate)
                            >= hot_lists.source_time(saved)
                        ):
                            saved = candidate
                        elif saved:
                            error = "新快照早于已有榜单"
                            latest = []
                    if latest:
                        if hot_lists.fresh({name: latest}, now):
                            boards[name] = latest
                        else:
                            error = "榜单时间过期"
                            latest = []
                    count = len(latest)
                else:
                    valid = [a for r in rows if (a := article(name, r, now))]
                    count = len(valid)
                    articles.extend(valid)
                checks[name] = dict(
                    time=now,
                    count=count,
                    error=error or ("" if count else "无近期条目"),
                )
                if name in boards:
                    checks[name]["via"] = boards[name][0]["via"]
            cities = locations(store)
            events = await asyncio.to_thread(
                integrate, load(store, "events", []), articles, cities, now
            )
            # 仅对可能值得提醒的原文做额外核对。核验失败在下一轮重试。
            pending = [
                r
                for e in events
                if e["kind"]
                for r in e["reports"]
                if r["timed"]
                and not r["verified"]
                and now - r["stamp"] <= URGENT_TTL
                and not EXCLUDE.search(r["title"])
                and (
                    IMPACT.search(r["title"])
                    or OFFICIAL.search(r["title"])
                    or e["mode"] == "follow"
                )
            ]
            signals = TrendIndex(boards)
            pending = sorted(pending, key=lambda row: -priority(row, signals))[:10]
            for row, verified in zip(
                pending, await asyncio.gather(*(verify(r) for r in pending))
            ):
                row["verified"] = verified
            if not running(store) or revision != self.revision:
                return
            save(store, "checks", checks)
            save(store, "weibo_history", saved)
            save(store, "boards", boards)
            save(store, "events", events)
            store.audit(
                None,
                "公开新闻采集",
                f'检查 {len(due)} 个来源，获取 {len(articles)} 条，候选池 {len(events)} 件，核验通过 {sum(r["verified"] for r in pending)} 条',
            )
            self.next_delivery = 0

    async def notify(self):
        now = time.time()
        if now < self.next_delivery:
            return
        self.next_delivery = now + 60
        notice = deliver(self.store, now)
        if notice:
            if self.jobs.presence:
                self.jobs.presence.publish(dict(state="breaking", **notice))
            if settings(self.store).desktop:
                try:
                    ok = await desktop(notice["content"])
                except OSError:
                    ok = False
                self.store.audit(
                    None,
                    "重要新闻桌面通知",
                    "已提交" if ok else "桌面不可用，已保留收件箱",
                )

    async def maintain(self):
        while True:
            self.wake.clear()
            try:
                if running(self.store):
                    await self.refresh()
                    await self.notify()
                from runtime import success
                success()
            except Exception as exc:
                self.store.audit(None, "公开新闻监测失败", type(exc).__name__)
            try:
                await asyncio.wait_for(self.wake.wait(), 15)
            except asyncio.TimeoutError:
                pass


def routes(app, jobs):
    store = jobs.store
    watch = app.state.news_watch = Watch(jobs)

    @app.get("/api/news")
    async def listing():
        return dict(
            settings=settings(store).model_dump(),
            running=running(store),
            checking=watch.lock.locked(),
            cities=locations(store),
            checks=load(store, "checks", {}),
            boards=hot_lists.fresh(load(store, "boards", {}), time.time()),
            weibo_history=hot_lists.weibo_history(
                load(store, "weibo_history", []), time.time()
            ),
            platforms=[*hot_lists.BOARDS, news_agent.TRENDING],
            events=ranked(store, time.time()),
        )

    @app.post("/api/news/settings")
    async def update(req: Settings):
        if any(not re.fullmatch(r"[一-龥]{2,12}", city) for city in req.cities):
            raise HTTPException(400, "请填写 2 至 12 个汉字的城市名")
        req.cities = list(dict.fromkeys(news_agent.city_name(c) for c in req.cities))
        watch.revision += 1
        save(store, "settings", req.model_dump())
        watch.next_delivery = 0
        watch.wake.set()
        store.audit(None, "新闻监测设置", "已开启" if req.enabled else "已关闭")
        return await listing()

    @app.post("/api/news/refresh")
    async def refresh():
        if not running(store):
            raise HTTPException(
                409, "请开启新闻监测和联网推荐，选择兴趣与热点或仅公开资讯"
            )
        if watch.lock.locked():
            raise HTTPException(409, "正在更新新闻")
        last = max((v["time"] for v in load(store, "checks", {}).values()), default=0)
        if time.time() - last < 60:
            raise HTTPException(429, "一分钟内已刷新，请稍后再试")
        await watch.refresh(True)
        await watch.notify()
        return await listing()

    @app.post("/api/news/{ident}/{mode}")
    async def feedback(ident: str, mode: Literal["follow", "mute", "normal"]):
        events = load(store, "events", [])
        target = next((e for e in events if e["id"] == ident), None)
        if not target:
            raise HTTPException(404, "事件已过期")
        target["mode"] = mode
        watch.revision += 1
        save(store, "events", events)
        watch.wake.set()
        return await listing()
