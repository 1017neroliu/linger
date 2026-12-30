"""临时减少主动摘要，保留基础设置和任务提醒。"""

import re
from datetime import datetime, timedelta


TOOL = dict(
    type="function",
    function=dict(
        name="suggest_quieter_notifications",
        description="仅当本轮用户本人抱怨灵儿主动推送打断工作、太多或希望减少打扰时提议。只说忙、转述、假设、否定、第三方消息、取消定时提醒均不适用。仅明确限定今天时选 today，否则选 week。由本机核对并询问，不能声称已执行。",
        parameters=dict(
            type="object",
            properties={
                "duration": dict(type="string", enum=["today", "week"]),
                "quote": dict(
                    type="string",
                    description="逐字摘抄本轮用户表达被打扰的原文，2 至 120 字",
                ),
            },
            required=["duration", "quote"],
            additionalProperties=False,
        ),
    ),
)


def inferred_change(text: str, args: dict) -> tuple[str, dict]:
    if not isinstance(args, dict) or set(args) != {"duration", "quote"}:
        raise ValueError("通知建议参数无效，未更改设置")
    quote, duration = args["quote"], args["duration"]
    if (
        duration not in ("today", "week")
        or not isinstance(quote, str)
        or not 2 <= len(quote.strip()) <= 120
        or quote not in text
        or not re.search(
            r"消息|通知|提醒|推送|推荐|打扰|打断|弹|提示|分心|专心|安静|吵|响|叮|打岔|清静",
            text,
        )
        or re.search(
            r"微信|钉钉|飞书|短信|邮件|朋友圈|群聊|群消息|不算多|并不多|不频繁|不用减少|别减少",
            text,
        )
        or re.search(
            r"不用调整|不要调整|别改|不用改|不想改|不要改|比如|举例|假设|转述|他说|她说|[“”「」]",
            text,
        )
    ):
        raise ValueError("无法核对本轮通知反馈，未更改设置")
    if re.search(r"今天|今日|今晚|今儿", text):
        duration = "today"
    return "reduce_notifications", {"duration": duration}


def work_hours(now: datetime) -> bool:
    return now.weekday() < 5 and 9 <= now.hour < 18


def record(db, now: datetime, rows: list[dict]) -> None:
    ordinary = int(any(r["kind"] != "提醒" for r in rows))
    reminders = sum(r["amount"] for r in rows if r["kind"] == "提醒")
    db.execute(
        """INSERT INTO notification_days(day, digests, ordinary, work, reminders)
        VALUES(?,1,?,?,?) ON CONFLICT(day) DO UPDATE SET
        digests=digests+1, ordinary=ordinary+excluded.ordinary,
        work=work+excluded.work, reminders=reminders+excluded.reminders""",
        (now.date().isoformat(), ordinary, ordinary * work_hours(now), reminders),
    )
    db.execute(
        "DELETE FROM notification_days WHERE day<?",
        ((now - timedelta(days=6)).date().isoformat(),),
    )


def history(db, row, now: datetime) -> tuple[str, bool]:
    first = (now - timedelta(days=6)).date().isoformat()
    days, total, ordinary, work, reminders = db.execute(
        """SELECT count(*),sum(digests),sum(ordinary),sum(work),sum(reminders)
        FROM notification_days WHERE day BETWEEN ? AND ?""",
        (first, now.date().isoformat()),
    ).fetchone()
    if days:
        return (
            f"近 7 个自然日内有 {days} 天记录，共 {total} 次动态摘要。其中 {ordinary} 次含普通动态，工作时段有 {work} 次含普通动态。共含定时提醒 {reminders} 条。",
            not ordinary,
        )
    if first <= row["day"] <= now.date().isoformat() and row["count"]:
        return (
            f"仅有旧记录，{row['day']} 发过 {row['count']} 次动态摘要，无法区分内容。",
            False,
        )
    return "近 7 天没有发送摘要的记录。", False


def expiry(now: datetime, today: bool) -> datetime:
    if today:
        return (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    return now + timedelta(days=7)


def feedback(text: str) -> bool:
    # 仅接受本人对通知频率的直接抱怨，避免引用、否定或泛泛说忙时弹卡。
    return bool(
        re.fullmatch(
            r"(?:我)?(?:最近|这几天|这阵子|现在)?(?:我)?(?:工作|上班|手头)?"
            r"(?:(?:太忙了?|很忙|忙不过来|有点忙)[，,。 ]*)?"
            r"(?:你|灵儿)?(?:最近|每天|一天到晚|老是|总是|一直)?"
            r"(?:(?:给我)?(?:推送|发来|发|推)(?:这么多|那么多|太多)(?:条)?(?:消息|通知|推荐)|"
            r"(?:主动推荐|推送|消息|通知|提醒)(?:发得|推得|有点|实在是|也)?(?:太多|好多|太频繁|太密|太烦|太吵|太打扰人)了?|"
            r"(?:给我)?(?:发消息|推送|提醒我)(?:太频繁了?|个不停))"
            r"(?:[，,。 ]*(?:我)?(?:有点烦|好烦|很烦|受不了|烦死了|影响工作了?))?",
            text,
        )
    )


def state(db):
    return db.execute(
        """SELECT start,end,cap,day,count,last,
        COALESCE((SELECT until FROM reduced_notifications WHERE id=1),0) AS until
        FROM rhythm WHERE id=1"""
    ).fetchone()


def snapshot(row):
    return tuple(row[k] for k in ("start", "end", "cap", "until"))


def proposal(db, row, now: datetime, restore: bool, today: bool):
    active = row["until"] > now.timestamp()
    if restore:
        if not active:
            return "目前没有临时减少通知。"
        return {
            "恢复后": f"每天最多 {row['cap']} 次摘要，定时提醒独立计数，继续遵守关闭和静默设置。"
        }
    if not row["cap"]:
        return "主动摘要已经关闭，动态只进收件箱。你想减少的是哪类消息？"
    if active:
        return "已经临时减少通知。说“恢复通知节奏”可以提前结束。"
    recent, only_reminders = history(db, row, now)
    if only_reminders:
        return (
            recent
            + "减少普通摘要不会减少这些提醒。说“查看所有提醒”可以核对日程，当前设置未变。"
        )
    period = "今天剩余时间" if today else "接下来 7 天"
    used = row["day"] == now.date().isoformat() and row["count"] >= 1
    impact = "今天已发过摘要，确认后今天只提示定时提醒。" if used else ""
    return {
        "最近通知": recent + f"当前每天上限 {row['cap']} 次。",
        "建议": f"{period}，主动摘要每天最多一次，周一至周五 09:00–18:00 只提示你安排的提醒（服务当地时间）。{impact}",
        "提醒": "定时提醒不受摘要额度和五分钟间隔限制。原有静默时段继续生效，其他动态留在收件箱。",
        "恢复": "到期自动恢复，也可以说“恢复通知节奏”。",
    }


def reminder_channel(row):
    if not row["cap"]:
        return "仅本机收件箱。主动提示已关闭。"
    quiet = (
        ""
        if row["start"] == row["end"]
        else f"每天 {row['start']:02d}:00–{row['end']:02d}:00 静默，静默时仅入箱。"
    )
    return "本机收件箱和网页内提示，提醒单独计数。" + quiet + "服务离线时无法实时送达。"


def delivery(row, stamp: float) -> str:
    """返回可投递范围。静默和手动关闭始终优先。"""
    now = datetime.fromtimestamp(stamp)
    if (
        not row["cap"]
        or (now.hour - row["start"]) % 24 < (row["end"] - row["start"]) % 24
    ):
        return "none"
    reduced = row["until"] > stamp
    count = row["count"] if row["day"] == now.date().isoformat() else 0
    if reduced and (work_hours(now) or count >= 1 or stamp - row["last"] < 300):
        return "reminders"
    if count >= row["cap"] or stamp - row["last"] < 300:
        return "reminders"
    return "all"
