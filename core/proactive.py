"""本机候选准备与摘要投递。仅在现有摘要事务内消费额度。"""

import asyncio
import hashlib
import json
import time
from datetime import datetime

from memory import turn_topics
from core.proactive_review import collect as review, configure as configure
from news_agent import topic_match

THRESHOLD = 0.80


def rank(store, stamp: float, *, history=False) -> list[dict]:
    from discovery import card_available, config, content_mode

    if turn_topics.ingest(store, stamp)[1]:
        return []
    today = datetime.fromtimestamp(stamp).date().isoformat()
    news = []
    from core.news_watch import running

    # 持续监测启用后由同一条新闻投递链统一控制门槛，避免旧卡重复打扰。
    if (
        config(store)["enabled"]
        and content_mode(store) != "news"
        and not running(store)
    ):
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
        if group["due"] and group["due"] < today and not history:
            continue
        # 每个主题一周内只主动提一次。日期提醒预留到当天。
        key = hashlib.sha256(group["key"].encode()).hexdigest()
        if key in sent:
            continue
        choices = []
        if (
            group["due"] == today
            or (history and group["due"] and group["due"] < today)
            or (not group["due"] and 600 <= age < (7 if history else 3) * 86400)
        ):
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
        if history and not choices and group["preference"] and not group["due"]:
            choices.append(
                dict(
                    kind="兴趣",
                    text="可在本机主题中查看或纠正这条兴趣。",
                    score=0.5,
                    reason="近期对话提到了这项偏好，仅供回看。",
                )
            )
        if not choices:
            continue
        best = max(choices, key=lambda c: c["score"])
        score = round(
            min(0.99, best["score"] + min(0.05, 0.02 * (len(group["mids"]) - 1))), 3
        )
        if history or score >= THRESHOLD:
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


def prepare(store, stamp):
    return review(store, stamp)["ready"]


def deliver(store, stamp, trigger):
    # 摘要事务内重读最新用户发言与目标状态，无效的排队记录不消耗额度。
    from core import notification_policy as policy

    if policy.delivery(policy.state(store.db), stamp) != "all":
        return []
    candidates = [r for r in review(store, stamp)["items"] if r["ready"]]
    if not candidates:
        return []
    row = max(candidates, key=lambda c: c["score"])
    day = datetime.fromtimestamp(stamp).date().isoformat()
    if not store.db.execute(
        "UPDATE proactive_trial SET day=? WHERE id=1 AND day<>? AND enabled=1",
        (day, day),
    ).rowcount:
        return []
    body = f"为什么现在：{row['reason']}\n下一步：{row['text']}"
    item = store.notify(row["sid"], "目标变化", row["topic"], body)
    store.db.execute(
        "UPDATE proactive_review SET activity=?,queued=0 WHERE id=?", (item, row["id"])
    )
    store.db.execute(
        "INSERT INTO proactive_activity SELECT activity,mid,source FROM proactive_review WHERE id=?",
        (row["id"],),
    )
    store.audit(
        row["sid"],
        "主动推送",
        json.dumps(
            dict(
                trigger=trigger,
                item=item,
                kind="目标变化",
                sid=row["sid"],
                mids=[row["mid"]] if row["mid"] else [],
                score=row["score"],
                review=row["id"],
            ),
            ensure_ascii=False,
        ),
    )
    from core import quality_events
    quality_events.record(store, "proactive", "pending", item=item)
    return [row["topic"] + " · " + row["reason"]]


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
                app.state.proactive_ready = trigger if prepare(store, stamp) else ""
                if app.state.proactive_ready:
                    jobs.presence.publish(dict(state="delivery"))
            from runtime import success
            success()
        except Exception as exc:
            store.audit(None, "主动候选整理失败", type(exc).__name__)
        try:
            await asyncio.wait_for(wake.wait(), timeout=60)
            wake.clear()
            trigger = "对话结束"
        except asyncio.TimeoutError:
            trigger = "定时检查"
