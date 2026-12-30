"""本机派生建议的停止状态。独立屏蔽不依赖原消息，不修改计划或用户资料。"""

import re
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS followup_state(
 subject TEXT, topic TEXT, scope TEXT, state TEXT, until REAL, source_mid INTEGER,
 updated_at REAL, PRIMARY KEY(subject,topic,scope));
CREATE INDEX IF NOT EXISTS followup_scope ON followup_state(subject,scope);
CREATE TABLE IF NOT EXISTS followup_sources(mid INTEGER PRIMARY KEY,digest TEXT UNIQUE);
CREATE TRIGGER IF NOT EXISTS followup_excluded AFTER INSERT ON excluded BEGIN
 DELETE FROM followup_sources WHERE digest=new.digest;
END;
CREATE TRIGGER IF NOT EXISTS followup_edit AFTER UPDATE OF content,role,sid ON messages BEGIN
 DELETE FROM followup_sources WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS followup_remove AFTER DELETE ON messages BEGIN
 DELETE FROM followup_sources WHERE mid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS followup_cleanup AFTER DELETE ON followup_sources BEGIN
 DELETE FROM followup_state WHERE source_mid=old.mid;
END;
"""
OTHERS = r"表弟|表妹|堂弟|堂妹|弟弟|妹妹|哥哥|姐姐|朋友|同事"
PERSON = OTHERS + "|我"
JOB = r"找工作|求职|找岗位|找到了?工作|入职|拿到(?:了)?offer"
INDIRECT = re.compile(
    r'比如|举例|假设|如果|要是|假如|转述|引用|他说|她说|例句|怎么说|[“”「」『』‘’"\'`]|是否|难道|是不是|[吗么？?]'
)
STOP = r"(?:别|不要|不用|无需|不必|不想|停止|暂停)(?:再|继续)?(?:提起|提到|提|跟进|关注|推荐|推送|聊|问|管)|不再关注|不喜欢|取消关注|不感兴趣|先放放|先放一放|放一放|先搁置"
DONE = r"找到了?工作|入职|拿到(?:了)?offer|已经?解决|解决了|已经?完成|完成了|办完了?|搞定[了啦]|结束了|跑完了|学完了"
RESUME = r"(?:重新|恢复|继续)(?:关注|跟进|推荐|聊|提)|撤销屏蔽"


def canonical(topic):
    return (
        re.sub(r"\s+", "", topic)
        .casefold()
        .replace("求职", "找工作")
        .replace("找岗位", "找工作")
    )


def pair(label):
    label = canonical(label)
    who = re.search(OTHERS, label) or re.search(PERSON, label)
    if re.search(JOB, label):
        return (who[0] if who else "我", "找工作")
    if who and who.start() == 0:
        label = label[who.end() :].lstrip("的")
    return (who[0] if who and who.start() == 0 else "我", label)


def set_state(
    store,
    subject,
    topic,
    state,
    stamp,
    *,
    scope="topic",
    until=0,
    mid=None,
    source=None,
):
    db = store.db
    if state == "active":
        db.execute(
            "DELETE FROM followup_state WHERE subject=? AND topic=? AND scope=?",
            (subject, topic, scope),
        )
        return
    if mid:
        db.execute("INSERT OR IGNORE INTO followup_sources VALUES(?,?)", (mid, source))
    db.execute(
        "INSERT OR REPLACE INTO followup_state VALUES(?,?,?,?,?,?,?)",
        (subject, topic, scope, state, until, mid, stamp),
    )
    if scope == "topic" and state in ("blocked", "done"):
        for row in store.rows("SELECT DISTINCT key FROM turn_topics"):
            if pair(row["key"]) == (subject, topic):
                db.execute("DELETE FROM turn_topics WHERE key=?", (row["key"],))


def muted(store, stamp):
    return {
        pair(r["topic"])
        for r in store.rows(
            """SELECT topic FROM discovery_muted WHERE until>?
        UNION SELECT topic FROM discovery_interests WHERE status IN ('paused','rejected','removed')""",
            stamp,
        )
    }


def blocked(store, label, stamp, scope="topic"):
    subject, topic = pair(label)
    return bool(
        store.db.execute(
            """SELECT 1 FROM followup_state WHERE subject=? AND topic=?
        AND scope IN ('topic',?) AND (until=0 OR until>?)""",
            (subject, topic, scope, stamp),
        ).fetchone()
    )


def signals(store, sid, text, when, mid, source):
    """逐分句处理改口。返回可提取的片段，结束或指代不清的片段永不作为新证据。"""
    if INDIRECT.search(text) or len(text) > 800:
        return ""
    normal = []
    previous = ""
    for part in re.split(r"[，,。；;！!\n]", text):
        if re.search(
            r"还没|尚未|并未|没有|并非|不是|没找到|未解决|未完成|(?:取消|撤掉|撤销|删除|不用|别再|不要).{0,16}提醒|忘掉|忘记",
            part,
        ):
            continue
        part = part.strip()
        stop = re.search(STOP, part)
        resume = re.search(RESUME, part)
        done = re.search(DONE, part, re.I)
        if (
            done
            and not stop
            and re.search(
                "等到|希望|祝|以后|将要|准备|即将|还要|会入职|能找到|想找到|之前|之后|的话|就好|才能|争取",
                part,
            )
        ):
            continue
        if not (stop or done or resume):
            normal.append(part)
            continue
        who = re.search(PERSON, re.sub(r"^(?:请)?(?:帮我|我想|我不|我先)", "", part))
        if re.search(JOB, part, re.I):
            who = re.search(OTHERS, part) or who
            label = (
                who[0] if who else previous if re.search("他|她", part) else ""
            ) + "找工作"
        else:
            label = re.sub(f"{STOP}|{RESUME}|{DONE}", "", part)
            label = re.sub(
                r"^(?:以后|今后|请|帮我|这周|本周|今天|先|我|已经|已|再|关于)+|(?:这件事|这事|好了|了|吧|啦|谢谢你?)+$",
                "",
                label,
            ).strip()
            label = re.sub("(?:这周|本周|今天|已经|已)$", "", label)
        named = re.fullmatch(OTHERS, label)
        if (
            named
            or label
            in (
                "",
                "这个",
                "那个",
                "他",
                "她",
                "他的",
                "她的",
                "这事",
                "那件事",
                "这件事",
                "它",
            )
            or label == "找工作"
        ):
            recent = store.rows(
                "SELECT DISTINCT topic FROM turn_topics WHERE sid=? AND mid<? ORDER BY mid DESC LIMIT 10",
                sid,
                mid,
            )
            if named:
                recent = [r for r in recent if pair(r["topic"])[0] == label]
            elif label == "找工作":
                recent = [r for r in recent if pair(r["topic"])[1] == "找工作"]
            if re.search("他|她", part):
                recent = [r for r in recent if pair(r["topic"])[0] != "我"]
            if not recent and label == "找工作" and not re.search("他|她", part):
                recent = [dict(topic="我找工作")]
            if len(recent) != 1:
                if not resume:
                    for row in recent:
                        set_state(
                            store,
                            *pair(row["topic"]),
                            "clarify",
                            when.timestamp(),
                            mid=mid,
                            source=source,
                        )
                continue
            label = recent[0]["topic"]
        if not re.fullmatch(r"[\w][\w .+#-]{1,63}", label):
            continue
        subject, topic = pair(label)
        previous = subject
        state = "blocked" if stop else "done" if done else "active"
        until = 0
        if stop and re.search("这周|本周|今天|先放|搁置|暂停", part):
            state = "paused"
            days = 7 - when.weekday() if re.search("这周|本周", part) else 1
            until = datetime.combine(
                when.date() + timedelta(days=days), datetime.min.time()
            ).timestamp()
        if state == "active":
            normal.append("关注" + label)
        # 明确拒绝等同于独立屏蔽。完成与暂缓属于可删除的来源派生状态。
        if state not in ("active", "blocked") and store.rows(
            "SELECT 1 FROM followup_state WHERE subject=? AND topic=? AND state='blocked'",
            subject,
            topic,
        ):
            continue
        set_state(
            store,
            subject,
            topic,
            state,
            when.timestamp(),
            until=until,
            mid=None if state == "blocked" else mid,
            source=source,
        )
    return "，".join(normal)
