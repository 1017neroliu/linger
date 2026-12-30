"""本机日程。计划时刻使用 Unix 时间，日界与 cron 使用服务当地日期。"""

import heapq
import re
from datetime import date, datetime, time, timedelta

from croniter import croniter

SCHEMA = """
CREATE TABLE IF NOT EXISTS agenda_migrations(version INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS reminder_occurrences(
 job_id INTEGER NOT NULL, scheduled_at REAL NOT NULL, fired_at REAL NOT NULL,
 state TEXT NOT NULL, activity_id INTEGER NOT NULL UNIQUE,
 PRIMARY KEY(job_id,scheduled_at));
CREATE INDEX IF NOT EXISTS reminder_dates ON reminder_occurrences(scheduled_at);
CREATE INDEX IF NOT EXISTS reminder_links ON activity_links(job,item);
CREATE TABLE IF NOT EXISTS reminder_delivery(
 activity_id INTEGER PRIMARY KEY, scope TEXT NOT NULL, cap INTEGER NOT NULL,
 start INTEGER NOT NULL, end INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS clear_reminder_delivery AFTER DELETE ON activity_items BEGIN
 DELETE FROM reminder_delivery WHERE activity_id=old.id;
END;
CREATE TRIGGER IF NOT EXISTS clear_session_delivery AFTER DELETE ON sessions BEGIN
 DELETE FROM reminder_delivery WHERE activity_id IN (SELECT id FROM activity_items WHERE sid=old.id);
END;
CREATE TRIGGER IF NOT EXISTS clear_reminder_decision AFTER DELETE ON reminder_occurrences BEGIN
 DELETE FROM reminder_delivery WHERE activity_id=old.activity_id;
END;
INSERT OR IGNORE INTO agenda_migrations VALUES(1);
"""


def next_due(expr, timestamp):
    if len(expr.split()) != 5 or not croniter.is_valid(expr):
        raise ValueError("请输入五段 cron 表达式")
    try:
        iterator = croniter(
            expr, datetime.fromtimestamp(timestamp), max_years_between_matches=8
        )
        # 跳过夏令时缺失的墙钟时刻，重复时刻只取首次。
        while True:
            local = iterator.get_next(datetime)
            due = local.replace(fold=0).timestamp()
            if due > timestamp and datetime.fromtimestamp(due) == local:
                return due
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError("未来八年内未找到触发时间") from exc


def display(stamp):
    local = datetime.fromtimestamp(stamp).astimezone()
    return f'{local:%Y-%m-%d} 星期{"一二三四五六日"[local.weekday()]} {local:%H:%M:%S %Z UTC%z}'


def hour(period, value):
    h = int(value)
    if period in ("下午", "晚上") and 1 <= h <= 11:
        h += 12
    if period == "凌晨" and h == 12:
        h = 0
    if period == "中午" and h == 1:
        h = 13
    bounds = {
        "凌晨": (0, 5),
        "早上": (5, 11),
        "上午": (5, 11),
        "中午": (11, 13),
        "下午": (13, 18),
        "晚上": (18, 23),
    }
    low, high = bounds.get(period, (0, 23))
    if not low <= h <= high:
        raise ValueError(
            "时段与钟点不一致或日期有歧义，请用明确日期和 24 小时制说明，午夜请注明哪天 00:00。"
        )
    return h


def numbers(text):
    digits = "零一二三四五六七八九"

    def number(match):
        part = match[0].replace("两", "二")
        if "十" in part:
            tens, ones = part.split("十", 1)
            return str(
                (digits.index(tens) if tens else 1) * 10
                + (digits.index(ones) if ones else 0)
            )
        return str(digits.index(part))

    return re.sub(
        r"(?<!周)(?:[一二三四五六七八九两]?十[一二三四五六七八九]?|[零一二三四五六七八九两])(?=点|时|分|次)",
        number,
        text,
    )


DAY = r"(?:今天|明天|后天|(?:下|这)?周[一二三四五六日天]|\d{4}-\d\d-\d\d)"
CLOCK = r"(早上|上午|中午|下午|晚上|凌晨)?(\d{1,2})(?:[点时](?:(半)|(\d{1,2})分?)?|[:：](\d\d))"


def day_for(label, today):
    if "周" in label:
        index = "一二三四五六日".index(label[-1].replace("天", "日"))
        days = index - today.weekday()
        if label.startswith("下") or (days < 0 and label.startswith("周")):
            days += 7
        return today + timedelta(days=days)
    if "-" in label:
        return date.fromisoformat(label)
    return today + timedelta(days=["今天", "明天", "后天"].index(label))


def at(day, h, minute, now):
    local = datetime.combine(day, time(h, minute))
    stamp = local.timestamp()
    if (
        datetime.fromtimestamp(stamp) != local
        or local.replace(fold=1).timestamp() != stamp
    ):
        raise ValueError("当地时间因夏令时缺失或重复，请指定其他时间")
    if stamp <= now.timestamp():
        raise ValueError("这个提醒时间已经过去，请指定未来时间")
    return stamp


def spoken(text):
    # 只归一化时间短语，保留提醒正文和称呼。
    match = re.fullmatch(
        r"((?:请|帮我)?(?:明早|明儿早|明儿|今天|明天|后天|(?:下|这|每)?(?:礼拜|周)[一二三四五六日天])[^，,。]{0,20}?)(提醒我?|叫我)(.+)",
        text,
    )
    if match:
        prefix = (
            match[1]
            .replace("礼拜", "周")
            .replace("明儿早", "明天早上")
            .replace("明早", "明天早上")
            .replace("明儿", "明天")
        )
        return prefix + "提醒我" + match[3]
    return text


def query_day(text, now):
    value = text.rstrip("？?").replace("礼拜", "周").replace("今儿", "今天")
    match = re.fullmatch(
        rf"(?:列出|查看|看看)?({DAY})(?:有|的)?(?:什么|哪些)?(?:安排|日程|提醒|都排了啥|忙吗|要提醒我啥)(?:有哪些|是什么|有啥)?",
        value,
    )
    if match:
        return (day_for(match[1], now.date()) - now.date()).days


def parse(text, now):
    text = spoken(text)
    match = re.fullmatch(r"(?:请|帮我)?(.{1,40}?)[，, ]*提醒我?[，, ]*(.{1,500})", text)
    if match:
        when, body = match.groups()
        when = numbers(when.replace(" ", ""))
        when = re.sub("^今晚", "今天晚上", when)
        when = re.sub("^明晚", "明天晚上", when)
        if when.endswith(("午夜", "半夜", "正午")):
            if when.endswith("正午"):
                when = when[:-2] + "12点"
            else:
                raise ValueError("请明确午夜是哪天 00:00，再安排提醒")
        minutes = re.fullmatch(r"(\d{1,6})分钟后", when)
        if minutes:
            if not int(minutes[1]):
                raise ValueError("请指定正数分钟")
            return "reminder", dict(
                due=now.timestamp() + int(minutes[1]) * 60, text=body
            )
        m = re.fullmatch(f"({DAY}|每天|每周[一二三四五六日天])({CLOCK})?", when)
        if not m:
            if re.match(
                f"(?:{DAY}|每天|每周[一二三四五六日天])(?:早上|上午|中午|下午|晚上|凌晨|\\d)",
                when,
            ):
                raise ValueError("请核对日期和钟点，例如明天 09:30 提醒我交稿")
            return None
        label = m[1]
        if not m[2]:
            if label.startswith("每"):
                raise ValueError("请补充重复提醒的具体时间")
            return "clarify_time", dict(day=str(day_for(label, now.date())), text=body)
        h = hour(m[3], m[4])
        minute = 30 if m[5] else int(m[6] or m[7] or 0)
        if minute > 59:
            raise ValueError("分钟应在 0 到 59 之间")
        if label.startswith("每"):
            weekday = (
                "*"
                if label == "每天"
                else str("日一二三四五六".index(label[-1].replace("天", "日")))
            )
            return "repeat", dict(cron=f"{minute} {h} * * {weekday}", text=body)
        return "reminder", dict(
            due=at(day_for(label, now.date()), h, minute, now), text=body
        )
    m = re.fullmatch(
        rf"(?:(?:把)?提醒\s*#?(\d{{1,9}})\s*)?改(?:到|成|为|期到)?\s*({DAY})\s*({CLOCK})?",
        numbers(text),
    )
    if m:
        return "move", dict(
            id=int(m[1] or 0), day=str(day_for(m[2], now.date())), clock=m[3] or ""
        )
    if re.fullmatch(CLOCK, numbers(text)):
        return "supply_time", dict(clock=text)


def followup(store, sid, kind, values, now):
    """只承接本会话紧邻的澄清，未确认时不创建计划。"""
    previous = store.rows(
        """SELECT role,content FROM messages WHERE sid=? AND role IN ('user','assistant','notice','error','partial')
        ORDER BY id DESC LIMIT 2""",
        sid,
    )
    if previous and previous[0]["role"] == "user":
        previous.pop(0)
    prompt = (
        re.fullmatch(
            r"请补充 (\d{4}-\d\d-\d\d) 的提醒时间（24 小时制）：「(.+)」",
            previous[0]["content"],
        )
        if previous and previous[0]["role"] == "assistant"
        else None
    )
    if prompt and not values.get("id"):
        day = values.get("day", prompt[1])
        return parse(day + values["clock"] + "提醒我" + prompt[2], now)
    if kind == "supply_time":
        return None
    rows = store.rows(
        """SELECT id,due,text FROM jobs WHERE kind='reminder' AND status='等待中'
        AND cron='' AND ((?=0 AND sid=?) OR id=?) ORDER BY id DESC LIMIT 2""",
        values["id"],
        sid,
        values["id"],
    )
    if len(rows) != 1:
        raise ValueError(
            "请指定一条待执行的一次提醒，例如“提醒 #3 改到下周三”。可说“查看所有提醒”核对编号。"
        )
    row = rows[0]
    clock = values["clock"] or datetime.fromtimestamp(row["due"]).strftime("%H:%M")
    _, proposed = parse(values["day"] + clock + "提醒我改期", now)
    return "reschedule", dict(
        id=row["id"], text=row["text"], before=row["due"], due=proposed["due"]
    )


def reschedule(db, ident, text, before, after, sid=None):
    """调用方持有短事务。单条改期与目标批量确认使用相同的原值校验。"""
    if after <= datetime.now().timestamp():
        return False
    return bool(
        db.execute(
            """UPDATE jobs SET due=? WHERE id=? AND text=? AND due=? AND kind='reminder'
        AND cron='' AND status='等待中' AND (? IS NULL OR sid=?)""",
            (after, ident, text, before, sid, sid),
        ).rowcount
    )


def record(db, job, item, fired_at):
    db.execute(
        "INSERT INTO reminder_occurrences VALUES(?,?,?,?,?)",
        (job["id"], job["due"], fired_at, "完成", item),
    )


def upcoming(store):
    return store.rows(
        "SELECT id,due,text FROM jobs WHERE kind='reminder' AND status='等待中' ORDER BY due LIMIT 30"
    )


def query(store, day: date, limit=200):
    start = datetime.combine(day, time.min).timestamp()
    end = datetime.combine(day + timedelta(days=1), time.min).timestamp()
    rows = store.rows(
        """SELECT j.id,j.sid,j.text,j.cron,o.scheduled_at due,o.state status,o.fired_at,o.activity_id
        FROM reminder_occurrences o JOIN jobs j ON j.id=o.job_id
        WHERE o.scheduled_at>=? AND o.scheduled_at<? ORDER BY o.scheduled_at,j.id LIMIT ?""",
        start,
        end,
        limit + 1,
    )
    notes = []
    queue = []
    for row in store.rows(
        """SELECT id,sid,text,cron,due,status FROM jobs WHERE kind='reminder'
        AND status IN ('等待中','运行中','完成') AND due<? AND (due>=? OR (cron!='' AND status!='完成'))""",
        end,
        start,
    ):
        try:
            stamp = (
                row["due"] if row["due"] >= start else next_due(row["cron"], start - 1)
            )
            if stamp < end:
                heapq.heappush(queue, (stamp, row["id"], row))
        except ValueError:
            notes.append(f"提醒 #{row['id']} 的重复计划无法解析，请核对。")
    seen = {(r["id"], r["due"]) for r in rows}
    for _ in range(limit + 1):
        if not queue:
            break
        stamp, ident, row = heapq.heappop(queue)
        if (ident, stamp) not in seen:
            rows.append(
                dict(
                    row,
                    due=stamp,
                    status=row["status"] if stamp == row["due"] else "等待中",
                    fired_at=None,
                    activity_id=None,
                )
            )
        if row["cron"] and row["status"] != "完成":
            try:
                later = next_due(row["cron"], stamp)
                if later < end:
                    heapq.heappush(queue, (later, ident, row))
            except ValueError:
                notes.append(f"提醒 #{ident} 的重复计划无法解析，请核对。")
    # 旧回执只说明哪天入箱，不能反推原定时间。
    legacy = store.rows(
        """SELECT j.id,j.sid,j.text,j.cron,NULL due,'完成' status,a.id activity_id,
        CAST(strftime('%s',a.stamp) AS REAL) fired_at FROM activity_items a JOIN activity_links l ON l.item=a.id
        JOIN jobs j ON j.id=l.job LEFT JOIN reminder_occurrences o ON o.activity_id=a.id
        WHERE a.kind='提醒' AND o.activity_id IS NULL AND (j.due IS NULL OR j.status!='完成')
        AND date(a.stamp,'localtime')=? ORDER BY a.id LIMIT ?""",
        str(day),
        limit + 1,
    )
    rows.extend(legacy)
    rows.sort(
        key=lambda r: (r["due"] if r["due"] is not None else r["fired_at"], r["id"])
    )
    if len(rows) > limit or queue:
        first = rows[limit] if len(rows) > limit else dict(due=queue[0][0])
        notes.append(
            f"仅展开前 {limit} 项，自 {display(first['due'] or first['fired_at'])} 至次日 00:00 尚有未展示事项。"
        )
    for row in rows:
        row["source"] = "本机提醒"
    from core import calendar_local

    calendar = calendar_local.query(store.db, day, rows[:limit])
    return dict(
        reminders=rows[:limit],
        agenda_notes=notes,
        calendar=calendar,
        scope=calendar["coverage"],
    )


def describe(store, day):
    result = query(store, day)
    from core import calendar_local

    lines = [
        f"{day} · 本机待提醒事项及已入箱记录。",
        calendar_local.describe(result["calendar"]),
    ]
    for row in result["reminders"]:
        clock = (
            datetime.fromtimestamp(row["due"]).strftime("%H:%M")
            if row["due"] is not None
            else "原定时间未知"
        )
        state = "已入箱" if row["status"] == "完成" else row["status"]
        lines.append(f"{clock} · {state} · #{row['id']} {store.clean(row['text'])}")
    lines.extend(result["agenda_notes"])
    if len(lines) == 2 and not result["calendar"]["events"]:
        lines.append("暂无已安排的提醒。")
    return "\n".join(lines)
