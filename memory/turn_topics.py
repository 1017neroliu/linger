"""本机短期兴趣索引。保留逐条证据，聚合时重新校验，永不作为联网授权。"""

import json
import re
from datetime import date, datetime, timedelta

from core.next_steps import prepare
from recall import signature

SCHEMA = """
CREATE TABLE IF NOT EXISTS turn_topics(
 mid INTEGER, sid INTEGER, source TEXT, topic TEXT, key TEXT, preference INTEGER,
 goal INTEGER, due TEXT, stamp REAL, choices TEXT, PRIMARY KEY(mid,key));
CREATE INDEX IF NOT EXISTS turn_source ON turn_topics(source);
CREATE TABLE IF NOT EXISTS proactive_sent(key TEXT PRIMARY KEY, stamp REAL);
CREATE TRIGGER IF NOT EXISTS forget_turn_topic AFTER INSERT ON excluded BEGIN
 DELETE FROM turn_topics WHERE source=new.digest;
END;
CREATE TRIGGER IF NOT EXISTS revise_turn_topic AFTER UPDATE OF content,role ON messages BEGIN
 DELETE FROM turn_topics WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS remove_turn_topic AFTER DELETE ON messages BEGIN
 DELETE FROM turn_topics WHERE mid=old.id;
END;
"""
PREFERENCE = r"喜欢|偏好|关注|对.+感兴趣|感兴趣"
GOAL = r"计划|打算|准备|想要|想学|想去|要去|我要|在学|正在研究|正在学习|正在|得去|需要|想跟进|想了解"
WHEN = r"今天|明天|后天|下周[一二三四五六日天]|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}月\d{1,2}[日号]"
JOB = re.compile(
    r"(表弟|表妹|堂弟|堂妹|弟弟|妹妹|哥哥|姐姐|朋友|同事|我)?(?:最近|正在|在|想|准备|打算|开始|帮忙|帮)*(?:找工作|求职|找岗位)"
)
SKIP = re.compile(
    r"比如|举例|假设|如果|转述|提醒我|不要|不再|不想|不喜欢|没打算|不用|取消|别推|已完成|搞定了|[“”「」]"
)


def _eligible(store, text: str) -> bool:
    from discovery import has_sensitive
    from studio import expired

    return bool(
        text.strip()
        and store.clean(text) == text
        and not has_sensitive(text)
        and not expired(text)
        and not re.search(
            r"(?:不要|不用|别|不许|禁止)(?:再)?(?:记|保存|记录|总结|提取)|\[已过期\]|\[已删除\]|```|(?:^|\s)(?:/|~/|\.\./)|https?://|\bBearer\s|token\s*[:=]|私钥|口令|称呼我|叫我",
            text,
            re.I,
        )
    )


def canonical(topic: str) -> str:
    return (
        re.sub(r"\s+", "", topic)
        .casefold()
        .replace("求职", "找工作")
        .replace("找岗位", "找工作")
    )


def extract(text: str, day: date) -> list[dict]:
    from discovery import parse_date

    if (
        SKIP.search(text)
        or len(text) > 800
        or re.search(
            r"(?:需要|希望|想请|想让|要求)你|找工作(?:吗|了没)|没有在|不准备|不打算|不用管|不感兴趣|不需要|不打扰|已解决|有没有|想不想|是否|你喜欢|你需要",
            text,
        )
    ):
        return []
    result = {}
    for part in re.split(r"[。！？!?，,；;\n]", text):
        part = part.strip()
        if re.match(
            r"^(?:如何|能否|怎么|可以|请问|请你|请帮我|你能|帮我)", part
        ) and not JOB.search(part):
            continue
        match = re.search(WHEN, part)
        due = None
        if match:
            word = match[0]
            if word in ("今天", "明天", "后天"):
                due = day + timedelta(days=("今天", "明天", "后天").index(word))
            elif word.startswith("下周"):
                due = day + timedelta(
                    days=7
                    - day.weekday()
                    + "一二三四五六日天".index(word[-1].replace("天", "日"))
                )
            else:
                due = parse_date(word, day)
            if not due:
                continue
            part = part.replace(word, "")
        job = JOB.search(part)
        pref = bool(re.search(PREFERENCE, part))
        goal = bool(
            job
            or re.search(GOAL, part)
            or due
            and re.search("要|开会|面试|汇报|提交|沟通", part)
        )
        if job:
            topic = (job[1] or "") + "找工作"
        else:
            if not (pref or goal or re.search("在研究|在学|聊聊|面试|最近在", part)):
                continue
            topic = re.sub(
                r"^(?:我|最近|一直|比较|很|也|对|上午|下午|晚上|要|在研究|在学|在|聊聊|学习|喜欢看|喜欢|偏好|关注|有个|有一场|"
                + GOAL
                + r")+",
                "",
                part,
            ).strip()
            topic = re.sub(
                r"(?:感兴趣|的新闻|的动态|的最新进展|的进展|相关消息|方面的消息|一下|了)$",
                "",
                topic,
            ).strip()
        if not re.fullmatch(r"[\w][\w .+#-]{1,23}", topic) or topic in (
            "这个",
            "那个",
            "什么",
            "怎么",
            "一下",
            "继续",
            "看看",
            "学习",
        ):
            continue
        key = canonical(topic)
        deadline = due.isoformat() if due else ""
        result[key] = dict(
            topic=topic,
            key=key,
            preference=pref,
            goal=goal,
            due=deadline,
            choices=prepare(topic, goal, deadline),
        )
        if len(result) == 4:
            break
    return list(result.values())


def ingest(store, stamp: float) -> tuple[int, bool]:
    from discovery import state_get, state_set

    cursor = max(int(state_get(store, k, "0")) for k in ("turn_cursor", "clear_cursor"))
    rows = store.rows(
        """SELECT m.id,m.sid,m.content,t.created FROM messages m
        JOIN message_time t ON t.id=m.id WHERE m.role='user' AND m.id>?
        ORDER BY m.id LIMIT 64""",
        cursor,
    )
    if not rows:
        return 0, False
    extracted = 0
    with store.db:
        store.db.execute("BEGIN IMMEDIATE")
        for r in rows:
            mid, sid, text = r["id"], r["sid"], r["content"]
            try:
                when = datetime.fromisoformat(r["created"])
            except (ValueError, TypeError):
                continue
            if stamp - when.timestamp() > 14 * 86400 or not _eligible(store, text):
                continue
            source = signature(f"会话 {sid} · 消息 {mid}", text)
            if store.rows(
                """SELECT 1 FROM excluded WHERE digest=? UNION ALL SELECT 1 FROM pi_sessions WHERE sid=?
                    UNION ALL SELECT 1 FROM peers WHERE sid=? UNION ALL SELECT 1 FROM session_flags WHERE sid=? AND archived=1
                    UNION ALL SELECT 1 FROM message_attachments WHERE mid=?""",
                source,
                sid,
                sid,
                sid,
                mid,
            ):
                continue
            # 明确撤销或完成时，清理此前的同名候选。保留原发言和联网设置。
            correction = re.fullmatch(
                r"(?:我)?(?:不再关注|不喜欢|取消|不用跟进|别再推荐)(.{2,24}?)(?:了)?[。！]?",
                text,
            )
            if correction:
                store.db.execute(
                    "DELETE FROM turn_topics WHERE key=?", (canonical(correction[1]),)
                )
                continue
            finished = re.fullmatch(
                r"(表弟|表妹|堂弟|堂妹|弟弟|妹妹|哥哥|姐姐|朋友|同事|我)(?:已经|已)?找到工作了?[。！]?",
                text,
            )
            if finished:
                store.db.execute(
                    "DELETE FROM turn_topics WHERE key=?", (finished[1] + "找工作",)
                )
                continue
            for item in extract(text, when.date()):
                extracted += 1
                store.db.execute(
                    "INSERT OR IGNORE INTO turn_topics VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        mid,
                        sid,
                        source,
                        item["topic"],
                        item["key"],
                        item["preference"],
                        item["goal"],
                        item["due"],
                        when.timestamp(),
                        json.dumps(item["choices"], ensure_ascii=False),
                    ),
                )
        state_set(store, "turn_cursor", rows[-1]["id"])
    return extracted, len(rows) == 64


def aggregate(store, stamp: float) -> list[dict]:
    from discovery import valid_evidence

    blocked = {
        canonical(r["topic"])
        for r in store.rows(
            """SELECT topic FROM discovery_muted WHERE until>?
        UNION SELECT topic FROM discovery_interests WHERE status IN ('paused','rejected','removed')""",
            stamp,
        )
    }
    groups = {}
    for row in store.rows(
        """SELECT t.*,m.content FROM turn_topics t JOIN messages m ON m.id=t.mid
             WHERE stamp BETWEEN ? AND ? ORDER BY mid DESC LIMIT 256""",
        stamp - 14 * 86400,
        stamp,
    ):
        if row["key"] in blocked or not valid_evidence(
            store, dict(sid=row["sid"], mid=row["mid"], quote=row["content"]), {}
        ):
            continue
        group = groups.setdefault(row["key"], dict(row, mids=[], weight=0))
        group["mids"].append(row["mid"])
        group["weight"] += (1 + 0.5 * row["preference"] + 0.6 * row["goal"]) * 0.5 ** (
            (stamp - row["stamp"]) / 604800
        )
    return sorted(groups.values(), key=lambda g: -g["weight"])
