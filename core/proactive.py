"""本机候选准备与摘要投递。仅在现有摘要事务内消费额度。"""

import asyncio
import hashlib
import json
import time
from datetime import datetime

from memory import turn_topics
from news_agent import topic_match

THRESHOLD = 0.80


def rank(store, stamp: float) -> list[dict]:
    from discovery import card_available, config, content_mode

    today = datetime.fromtimestamp(stamp).date().isoformat()
    news = []
    from core.news_watch import running
    # 持续监测启用后由同一条新闻投递链统一控制门槛，避免旧卡重复打扰。
    if config(store)["enabled"] and content_mode(store) != "news" and not running(store):
        news = store.rows(
            """SELECT id,title,url,interest,status,topic,reason_quote FROM discovery_cards WHERE day=? AND status='active' AND kind='dynamic'
        AND opened=0 AND (interest=0 OR interest IN (SELECT id FROM discovery_interests WHERE status='active'))
        ORDER BY score DESC LIMIT 32""",
            today,
        )
        news = [card for card in news if card_available(store, card)]
    sent = {
        r["key"]
        for r in store.rows(
            "SELECT key FROM proactive_sent WHERE stamp>?", stamp - 7 * 86400
        )
    }
    ranked = []
    for group in turn_topics.aggregate(store, stamp):
        age = stamp - group["stamp"]
        if group["due"] and group["due"] < today:
            continue
        # 每个主题一周内只主动提一次。日期提醒预留到当天。
        key = hashlib.sha256(group["key"].encode()).hexdigest()
        if key in sent:
            continue
        choices = []
        if group["due"] == today or (not group["due"] and 600 <= age < 3 * 86400):
            choices = json.loads(group["choices"])
        for card in () if group["due"] else news:
            if (
                not card["url"]
                or not card["title"]
                or not topic_match(group["topic"], card["title"])
            ):
                continue
            article = "news:" + hashlib.sha256(card["url"].encode()).hexdigest()
            if article not in sent:
                choices.append(
                    dict(
                        kind="相关新闻",
                        text=card["title"] + "\n" + card["url"],
                        score=min(0.97, 0.68 + 0.10 * group["weight"]),
                        reason="当天新闻标题命中对话主题",
                        article=article,
                        card=card["id"],
                    )
                )
        if not choices:
            continue
        best = max(choices, key=lambda c: c["score"])
        score = round(
            min(0.99, best["score"] + min(0.05, 0.02 * (len(group["mids"]) - 1))), 3
        )
        if score >= THRESHOLD:
            ranked.append(
                dict(
                    best,
                    score=score,
                    key=key,
                    topic=group["topic"],
                    sid=group["sid"],
                    mids=group["mids"][:5],
                    weight=group["weight"],
                )
            )
    return sorted(ranked, key=lambda c: (-c["score"], -c["weight"]))


def deliver(store, stamp: float, trigger: str) -> list[str]:
    # 调用方持有 BEGIN IMMEDIATE，多个页面轮询时一并提交去重、收件箱与配额。
    selected = []
    articles = set()
    messages = set()
    for row in rank(store, stamp):
        if row.get("article") in articles or messages.intersection(row["mids"]):
            continue
        title = f"{row['kind']} · {row['topic']}"
        body = (
            row["text"]
            + f"\n\n依据：会话 {row['sid']} · 消息 {row['mids'][0]} · {row['reason']}"
        )
        item = store.notify(row["sid"], row["kind"], title, body)
        for key in [row["key"], row.get("article")]:
            if key:
                store.db.execute(
                    "INSERT OR REPLACE INTO proactive_sent VALUES(?,?)", (key, stamp)
                )
        if row.get("article"):
            articles.add(row["article"])
        messages.update(row["mids"])
        store.audit(
            row["sid"],
            "主动推送",
            json.dumps(
                dict(
                    trigger=trigger,
                    item=item,
                    kind=row["kind"],
                    reason=row["reason"],
                    sid=row["sid"],
                    mids=row["mids"],
                    score=row["score"],
                    card=row.get("card"),
                ),
                ensure_ascii=False,
            ),
        )
        selected.append(row["text"].splitlines()[0])
        if len(selected) == 2:
            break
    return selected


async def maintain(app, jobs):
    store = jobs.store
    wake = app.state.turn_finished
    trigger = "启动回补"
    while True:
        try:
            if not app.state.active_chats:
                stamp = time.time()
                store.db.execute(
                    "DELETE FROM turn_topics WHERE stamp<?", (stamp - 14 * 86400,)
                )
                store.db.execute(
                    "DELETE FROM proactive_sent WHERE stamp<?", (stamp - 7 * 86400,)
                )
                if trigger == "对话结束":
                    # 为前台的完成动作留出时间，避免快速连续对话时来回切换。
                    await asyncio.sleep(2.1)
                    if app.state.active_chats:
                        continue
                    stamp = time.time()
                count, more = turn_topics.ingest(store, stamp)
                if count and trigger == "对话结束" and not more:
                    jobs.presence.update(wake, "background", "curate")
                    try:
                        await asyncio.sleep(0.9)
                    finally:
                        jobs.presence.update(wake, "idle")
                if more:
                    trigger = "历史回补"
                    await asyncio.sleep(0.05)
                    continue
                app.state.proactive_ready = trigger if rank(store, stamp) else ""
                if app.state.proactive_ready:
                    jobs.presence.publish(dict(state="delivery"))
        except Exception as exc:
            store.audit(None, "主动候选整理失败", type(exc).__name__)
        try:
            await asyncio.wait_for(wake.wait(), timeout=60)
            wake.clear()
            trigger = "对话结束"
        except asyncio.TimeoutError:
            trigger = "定时检查"
