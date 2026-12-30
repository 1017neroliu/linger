"""只读 ICS 快照。只保存有限日期范围内的标题和时间，不解析附件或访问 URL。"""

import asyncio
import re
import sqlite3
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr
from fastapi import HTTPException
from pydantic import BaseModel, Field
from tzlocal import get_localzone


class Snapshot(BaseModel):
    content: str = Field(max_length=2_000_000)


def window(day):
    return day - timedelta(days=31), day + timedelta(days=367)


def instant(text, zone):
    if text.endswith("Z"):
        zone, text = "UTC", text[:-1]
    fmt = "%Y%m%d" if len(text) == 8 else "%Y%m%dT%H%M%S"
    try:
        return datetime.strptime(text, fmt).replace(
            tzinfo=ZoneInfo(zone) if zone else get_localzone()
        )
    except ZoneInfoNotFoundError as error:
        raise ValueError("未知时区") from error


def components(data):
    stack = []
    current = None
    seen = False
    for line in re.sub(r"\r?\n[ \t]", "", data.lstrip("\ufeff")).splitlines():
        if not line:
            continue
        key, sep, value = line.partition(":")
        name, _, params = key.partition(";")
        name = name.upper()
        if not sep:
            raise ValueError("缺少字段值")
        if name == "BEGIN":
            if not stack:
                if value != "VCALENDAR" or seen:
                    raise ValueError("仅支持一个日历")
                seen = True
            stack.append(value)
            if stack == ["VCALENDAR", "VEVENT"]:
                current = {"EXDATE": set(), "RDATE": set()}
        elif name == "END":
            if not stack or stack.pop() != value:
                raise ValueError("日历结构不完整")
            if value == "VEVENT":
                if not current or not current.get("UID"):
                    raise ValueError("缺少事件编号")
                yield current
                current = None
        elif stack == ["VCALENDAR", "VEVENT"]:
            match = re.search(r'(?:^|;)TZID="?([^";]+)', params, re.I)
            zone = match[1] if match else None
            if name in ("EXDATE", "RDATE"):
                current[name].update(
                    instant(v, zone).timestamp() for v in value.split(",")
                )
            elif name in ("DTSTART", "DTEND", "RECURRENCE-ID"):
                if "RANGE=" in params.upper():
                    raise ValueError("不支持批量改期")
                current[name] = instant(value, zone)
                if name == "DTSTART":
                    current["day"] = len(value) == 8
            elif name in ("STATUS", "UID", "SUMMARY", "DURATION", "RRULE", "SEQUENCE"):
                current[name] = value
    if stack or not seen:
        raise ValueError("日历结构不完整")


def duration(item, default):
    if "DTEND" in item:
        delta = item["DTEND"] - item["DTSTART"]
    elif "DURATION" in item:
        m = re.fullmatch(
            r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", item["DURATION"]
        )
        if not m:
            raise ValueError("时长无效")
        d, h, minute, s = map(int, m.groups("0"))
        delta = timedelta(days=d, hours=h, minutes=minute, seconds=s)
    else:
        delta = default
    if delta < timedelta(0):
        raise ValueError("结束时间早于开始")
    return delta


def expand(data: str, day: date) -> list:
    first, last = window(day)
    groups = {}
    for item in components(data):
        group = groups.setdefault(item["UID"], {})
        key = item["RECURRENCE-ID"].timestamp() if "RECURRENCE-ID" in item else None
        if int(item.get("SEQUENCE", 0)) >= int(group.get(key, {}).get("SEQUENCE", 0)):
            group[key] = item
    rows = {}
    remaining = 50000
    for uid, group in groups.items():
        base = group.pop(None, {})
        if base.get("STATUS") == "CANCELLED":
            continue
        start = base.get("DTSTART")
        if base and not start:
            raise ValueError("缺少开始时间")
        span = duration(base, timedelta(days=int(base.get("day", False))))

        def add(item, when):
            if when is None:
                raise ValueError("缺少例外开始时间")
            end = when + duration(item, span)
            if end.astimezone().date() < first or when.astimezone().date() >= last:
                return
            title = item.get("SUMMARY", base.get("SUMMARY", "未命名事件"))
            title = (
                re.sub(r"\\[nN]", " ", title)
                .replace("\\,", ",")
                .replace("\\;", ";")[:240]
            )
            rows[uid, when.timestamp()] = (
                when.timestamp(),
                end.timestamp(),
                title,
                int(item.get("day", False)),
            )
            if len(rows) > 10000:
                raise ValueError("日历过大")

        if start:
            times = {start.timestamp()} | base["RDATE"]
            rule = base.get("RRULE")
            if rule:
                rule = rule.upper()
                if base.get("day"):
                    rule = re.sub(
                        r"UNTIL=(\d{8})(?=;|$)",
                        lambda m: "UNTIL="
                        + instant(m[1], None)
                        .astimezone(ZoneInfo("UTC"))
                        .strftime("%Y%m%dT%H%M%SZ"),
                        rule,
                    )
                if (
                    re.search(r"(?:^|;)INTERVAL=(?![1-9]\d{0,4}(?:;|$))", rule)
                    or not re.search(
                        r"(^|;)FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;|$)", rule
                    )
                    or re.search("BY(SECOND|MINUTE|HOUR)=", rule)
                    or len(rule) > 512
                ):
                    raise ValueError("不支持此重复频率")
                for when in rrulestr(rule, dtstart=start):
                    remaining -= 1
                    if remaining < 0:
                        raise ValueError("重复次数过多")
                    if when.date() > last:
                        break
                    times.add(when.timestamp())
            for stamp in times - base["EXDATE"] - group.keys():
                add(base, datetime.fromtimestamp(stamp, start.tzinfo))
        for item in group.values():
            if item.get("STATUS") != "CANCELLED":
                add(item, item.get("DTSTART"))
    return sorted(rows.values())


def replace(db: sqlite3.Connection, rows, day: date) -> None:
    first, last = window(day)
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("DELETE FROM ics_events")
        db.execute("DELETE FROM ics_source")
        if rows is not None:
            db.executemany("INSERT INTO ics_events VALUES(?,?,?,?)", rows)
            db.execute(
                "INSERT INTO ics_source VALUES(1,?,?,?,0)",
                (time.time(), first.isoformat(), last.isoformat()),
            )
        db.commit()
    except BaseException:
        db.rollback()
        raise


def query(db: sqlite3.Connection, day: date, reminders=()) -> dict:
    source = db.execute("SELECT * FROM ics_source").fetchone()
    result = dict(
        updated=source["updated"] if source else None,
        events=[],
        coverage="只查了本机提醒，还未连接日历。",
    )
    if not source:
        return result
    if source["failed"] or not source["start"] <= day.isoformat() < source["stop"]:
        result["coverage"] = "日历读取失败或超出快照范围，日历安排未知。仅列本机提醒。"
        return result
    lo, hi = [
        datetime.combine(d, datetime.min.time()).timestamp()
        for d in (day, day + timedelta(days=1))
    ]
    result["coverage"] = (
        f"本机提醒和只读 ICS 快照 · 更新于 {datetime.fromtimestamp(source['updated']):%Y-%m-%d %H:%M}，不自动同步。"
    )
    events = result["events"]
    latest = None
    for row in db.execute(
        "SELECT * FROM ics_events WHERE start<? AND (stop>? OR start>=?) ORDER BY start",
        (hi, lo, lo),
    ):
        start, stop = row["start"], row["stop"]
        busy = any(
            start <= r["due"] < max(start + 1, stop)
            for r in reminders
            if r.get("due") is not None
        )
        event = dict(row, source="ICS", conflict=busy)
        if latest and (latest["stop"] > start or latest["start"] == start):
            latest["conflict"] = event["conflict"] = True
        if not latest or latest["stop"] < stop:
            latest = event
        events.append(event)
    return result


def describe(result):
    lines = [result["coverage"]]
    for event in result["events"]:
        label = (
            "全天"
            if event["all_day"]
            else datetime.fromtimestamp(event["start"]).strftime("%H:%M")
        )
        lines.append(
            f"ICS · {label} {event['title']}"
            + (" · 时间冲突" if event["conflict"] else "")
        )
    return "\n".join(lines)


def routes(app, store):
    db = store.db
    generation = 0

    @app.get("/api/calendar")
    async def status():
        return query(db, date.today())

    @app.post("/api/calendar")
    async def connect(snapshot: Snapshot):
        nonlocal generation
        generation += 1
        ticket, day = generation, date.today()
        try:
            rows = await asyncio.to_thread(expand, snapshot.content, day)
        except (
            ValueError,
            TypeError,
            OverflowError,
            KeyError,
            IndexError,
            ZeroDivisionError,
        ) as exc:
            if ticket == generation:
                db.execute(
                    "INSERT INTO ics_source(id,failed) VALUES(1,1) ON CONFLICT(id) DO UPDATE SET failed=1"
                )
            raise HTTPException(
                422, "日历读取失败，安排未知。请检查时区、重复规则和文件格式。"
            ) from exc
        if ticket != generation:
            raise HTTPException(409, "已取消或更换日历")
        replace(db, rows, day)
        return query(db, day)

    @app.post("/api/calendar/disconnect")
    async def disconnect():
        nonlocal generation
        generation += 1
        replace(db, None, date.today())
        return query(db, date.today())
