"""本机提醒、目标与跟进的只读帮助。查询不启动任务，不整理候选。"""

import re
import time
from datetime import datetime, timedelta

from core import agenda, goal_service, notification_policy, proactive_review
from memory import followup_state, summaries


# 独立创建的目标、提醒各有自己的普通会话。不可从项目、私聊或归档跨入。
ORDINARY = """SELECT id FROM sessions s WHERE
 NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=s.id AND archived=1)
 AND NOT EXISTS(SELECT 1 FROM conversation_projects WHERE child=s.id)
 AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=s.id)
 AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=s.id)"""


def _card(summary, actions, **facts):
    return dict(
        summary=summary,
        actions=actions,
        facts=[
            dict(label=k, value=str(v)) for k, v in facts.items() if v not in (None, "")
        ],
    )


def _time(stamp):
    return (
        datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S") if stamp else "未知"
    )


def _title(store, title, fallback):
    title = (title or "").split("\n")[0].strip()
    return title[:32] if summaries.safe(store, title) else fallback


def _select(rows, sid, text, context=None):
    if re.search(r"(?:本|这(?:个|次)?|当前)(?:会话|对话)", text):
        rows = [r for r in rows if r["sid"] == sid]
    number = re.search(r"(提醒|目标|任务|草稿|初稿)?\s*(?:[#＃]|编号)\s*(\d+)", text)
    if number:
        key = "draft" if number[1] in ("草稿", "初稿") else "id"
        return [r for r in rows if str(r.get(key, r["id"])) == number[2]]
    named = [r for r in rows if r["title"] and r["title"].casefold() in text.casefold()]
    if named:
        rows = named
    elif re.search(r"「[^」]+」|“[^”]+”", text):
        return []
    local = [r for r in rows if r["sid"] == sid]
    selected = [r for r in rows if context and r["id"] == context]
    return local or selected or rows


def _reminder_rows(store, day, minute):
    # 按计划时刻选本次发生，旧提醒只有入箱时间，不能用入箱时间倒推计划。
    # 发生表用于去重，只有同时核对活动关联及收件箱本身才证明仍有此条提醒。
    return [
        dict(r)
        for r in store.db.execute(
            f"""
        SELECT j.id,j.sid,j.text title,j.due,j.status,o.scheduled_at,o.fired_at,
            a.id item,a.seen,a.later,CAST(strftime('%s',a.stamp) AS REAL) inbox,
            d.scope,d.cap,d.start,d.end
        FROM jobs j
        LEFT JOIN reminder_occurrences o ON o.activity_id=(
            SELECT activity_id FROM reminder_occurrences WHERE job_id=j.id
            AND (:day IS NULL OR date(scheduled_at,'unixepoch','localtime')=:day)
            AND (:minute IS NULL OR strftime('%H:%M',scheduled_at,'unixepoch','localtime')=:minute)
            ORDER BY scheduled_at DESC LIMIT 1)
        LEFT JOIN activity_links l ON l.job=j.id AND l.item=coalesce(o.activity_id,(
            SELECT x.item FROM activity_links x JOIN activity_items i ON i.id=x.item
            WHERE x.job=j.id AND i.sid=j.sid AND i.kind='提醒'
            AND NOT EXISTS(SELECT 1 FROM reminder_occurrences WHERE activity_id=i.id)
            AND (:day IS NULL OR date(i.stamp,'localtime')=:day) AND :minute IS NULL
            ORDER BY x.item DESC LIMIT 1))
        LEFT JOIN activity_items a ON a.id=l.item AND a.sid=j.sid AND a.kind='提醒'
        LEFT JOIN reminder_delivery d ON d.activity_id=a.id AND d.activity_id=o.activity_id
        WHERE j.kind='reminder' AND j.sid IN ({ORDINARY}) AND (
            o.activity_id IS NOT NULL OR a.id IS NOT NULL OR (
            (:day IS NULL OR date(j.due,'unixepoch','localtime')=:day)
            AND (:minute IS NULL OR strftime('%H:%M',j.due,'unixepoch','localtime')=:minute)))
        ORDER BY j.id DESC""",
            dict(day=day, minute=minute),
        )
    ]


def _reminders(store, sid, text, now):
    rhythm = [dict(id="rhythm", label="核对通知节奏")]
    current = notification_policy.reminder_channel(notification_policy.state(store.db))
    day = re.search(r"昨天|前天|" + agenda.DAY, text)
    date = datetime.fromtimestamp(now).date()
    if day:
        try:
            if day[0] in ("昨天", "前天"):
                date -= timedelta(days=1 if day[0] == "昨天" else 2)
            else:
                date = agenda.day_for(day[0], date)
        except ValueError:
            return _card("请核对提醒日期。", rhythm, 当前设置=current)
    clock = re.search(agenda.CLOCK, agenda.numbers(text))
    minute = None
    if clock:
        try:
            h = agenda.hour(clock[1], clock[2])
        except ValueError:
            return _card("请核对提醒时间。", rhythm, 当前设置=current)
        m = 30 if clock[3] else int(clock[4] or clock[5] or 0)
        minute = f"{h:02d}:{m:02d}"
    choices = _select(
        _reminder_rows(store, str(date) if day else None, minute), sid, text
    )
    if not choices:
        return _card(
            "没找到对应的提醒记录，无法还原当时的情况。", rhythm, 当前设置=current
        )
    choices.sort(
        key=lambda r: r["fired_at"]
        or r["inbox"]
        or (r["due"] if r["due"] and r["due"] <= now else 0),
        reverse=True,
    )
    for row in choices[:2]:
        row["label"] = f"#{row['id']} " + _title(store, row["title"], "定时提醒")
    actions = [
        dict(id="job", ref=r["id"], label="查看提醒 " + r["label"]) for r in choices[:2]
    ]
    if len(choices) > 1:
        return _card(
            "有多条提醒，请按编号或名称选择。",
            actions + rhythm,
            **{
                r["label"]: _time(r.get("scheduled_at") or r.get("inbox") or r["due"])
                for r in choices[:2]
            },
        )
    r = choices[0]
    planned = r.get("scheduled_at") if r.get("item") or r.get("fired_at") else r["due"]
    facts = dict(
        原定时间=_time(planned), 发生时间=_time(r.get("fired_at")), 当前设置=current
    )
    if not r.get("item"):
        reason = (
            "有发生记录"
            if r.get("fired_at")
            else (
                "尚未到计划时间"
                if r["status"] == "等待中" and planned and planned > now
                else "没有发生记录"
            )
        )
        summary = f"{reason}，无法确认入箱。"
        facts["当前任务"] = r["status"]
    else:
        facts["收件箱"] = "标为已读" if r["seen"] else "标为未读"
        if r["later"] > now:
            facts["稍后提示"] = _time(r["later"])
        if r.get("inbox"):
            facts["入箱时间"] = _time(r["inbox"])
        if not r.get("scope"):
            summary = "已入箱，当时的网页提示策略无法还原。"
        elif r["scope"] == "none":
            why = (
                "主动提示已关闭"
                if not r["cap"]
                else f"处于静默时段（{r['start']:02d}:00–{r['end']:02d}:00）"
            )
            summary = f"已入箱，当时{why}，没有即时网页提示。"
        else:
            summary = "已入箱，当时允许网页提示，无法确认是否弹出。"
        facts["送达范围"] = "无法确认系统通知送达或本人是否看过。"
    return _card(r["label"] + " · " + summary, actions + rhythm, **facts)


def _goals(store, sid, text, now):
    overview = [dict(id="goals", label="查看目标")]
    rows = store.rows(
        f"""SELECT g.id,g.sid,g.title,g.done,d.id draft FROM goals g
        LEFT JOIN drafts d ON d.goal=g.id AND d.sid=g.sid
        WHERE g.sid IN ({ORDINARY}) ORDER BY g.done,g.id DESC"""
    )
    if not rows or re.search("稿|产物|文档", text):
        rows += store.rows(
            f"""SELECT NULL id,d.id draft,d.sid,d.title,max(v.revision) version
            FROM drafts d JOIN versions v ON v.draft=d.id WHERE d.goal IS NULL
            AND d.sid IN ({ORDINARY}) AND length(trim(v.body))>0
            GROUP BY d.id ORDER BY d.id DESC"""
        )
    context = store.db.execute(
        "SELECT goal FROM goal_context WHERE sid=?", (sid,)
    ).fetchone()
    rows = _select(rows, sid, text, context[0] if context else None)
    choices = []
    for row in rows:
        if row["id"] is None:
            g = dict(
                row,
                evidence=f"已存本机 · v{row['version']}",
                status="独立草稿",
                steps=[],
                revision=None,
                gap="",
                due_at="",
            )
        else:
            g = goal_service.read(store, row["id"])
            if g.get("invalid") or g["draft"] != row["draft"]:
                continue
        g["label"] = _title(store, g["title"], f"目标 #{g['id']}")
        choices.append(g)
        if len(choices) == 2:
            break
    if not choices:
        return _card("未找到可核实的目标或草稿，请检查来源和目标状态。", overview)
    actions = []
    for g in choices:
        if g["version"]:
            actions.append(
                dict(id="draft", label="打开草稿 · " + g["label"], ref=g["draft"])
            )
        else:
            actions.append(
                dict(id="session", label="回到会话 · " + g["label"], ref=g["sid"])
            )
    if len(choices) > 1:
        return _card(
            "有多个目标，请选择要继续的一项。",
            actions + overview,
            **{
                f"{g['label']} · "
                + (f"目标 #{g['id']}" if g["id"] else f"草稿 #{g['draft']}"): g[
                    "status"
                ]
                + " · "
                + g["evidence"]
                for g in choices
            },
        )
    g = choices[0]
    if g["version"]:
        actions.append(dict(id="session", label="回到原会话", ref=g["sid"]))
    step = g["step"] if g["steps"] or not g["version"] else "请核对已有草稿。"
    if g["version"] and g["steps"] and g["gap"] and g["gap"] not in step:
        step = f"初稿还在，仍缺{g['gap']}。可先核对初稿中的占位项。{step}"
    if g["status"] in goal_service.CLOSED:
        step = "可在目标页核对后恢复，当前状态未改变。"
    job = g.get("job")
    if job:
        actions.append(dict(id="job", label="核对生成任务", ref=job["id"]))
    return _card(
        f"「{g['label']}」{g['status']}，{g['evidence']}。{step}",
        actions + overview,
        目标修订=g["revision"],
        草稿记录=g["evidence"],
        材料缺口=g["gap"],
        步骤="、".join(f"{s['title']}（{s['status']}）" for s in g["steps"]),
        生成任务=job and job["status"],
        验收日=g["due_at"],
    )


def _goal_topics(store, sid, now):
    if not store.rows("PRAGMA table_info(goal_steps)"):
        return set(), {}
    # collect 会写入回看、整理游标、清理过期状态。这里只重算本会话步骤的有效指纹。
    scopes = {
        f"goal:{g['id']}"
        for g in store.rows(
            """SELECT g.id,g.sid,g.title,g.plan,s.source_mid FROM goals g
        LEFT JOIN goal_state s ON s.goal=g.id WHERE g.sid=?""",
            sid,
        )
        if goal_service.valid_source(store, g)
    }
    steps = {
        s["fingerprint"]: s
        for s in proactive_review.steps(store, session_id=sid)
        if s["scope"] in scopes
    }
    rows = store.rows(
        """SELECT r.kind,r.fingerprint,r.stamp,r.activity,a.stamp inbox
        FROM proactive_review r JOIN goal_steps s ON s.id=r.step JOIN goals g ON g.id=s.goal_id
        LEFT JOIN proactive_activity p ON p.activity=r.activity AND p.mid IS r.mid AND p.source IS r.source
        LEFT JOIN activity_items a ON a.id=p.activity AND a.kind='目标变化' AND a.sid=g.sid
        WHERE g.sid=? AND r.stamp>=? ORDER BY a.stamp DESC,r.stamp DESC,r.id DESC""",
        sid,
        now - proactive_review.WEEK,
    )
    topics = {}
    for r in rows:
        step = steps.get(r["fingerprint"])
        if step:
            pair = followup_state.pair(step["topic"])
            topics.setdefault((*pair, step["scope"]), dict(r, label=step["label"]))
    return scopes, topics


def _proactive(store, sid, text, now):
    actions = [dict(id="proactive", label="查看跟进与停推设置")]
    trial = store.db.execute("SELECT * FROM proactive_trial WHERE id=1").fetchone()
    enabled = (
        trial and trial["enabled"] and trial["started"] + proactive_review.WEEK <= now
    )
    facts = dict(当前主动跟进="已开启" if enabled else "未开启")
    pause = store.db.execute(
        "SELECT until FROM topic_pause WHERE sid=? AND until>?", (sid, now)
    ).fetchone()
    if pause:
        facts["本会话暂停至"] = _time(pause[0])
    scopes, topics = _goal_topics(store, sid, now)
    # 普通兴趣仅供回看。只核实当前会话中已经生成的条目，不因问帮助而提取新主题。
    from discovery import valid_evidence

    for r in store.rows(
        """SELECT t.topic,t.mid,t.source,m.content FROM turn_topics t
            JOIN messages m ON m.id=t.mid AND m.sid=t.sid AND m.role='user'
            JOIN proactive_review r ON r.mid=t.mid AND r.source=t.source AND r.kind=t.key
            WHERE r.step IS NULL AND t.sid=? AND t.stamp>=? ORDER BY t.stamp DESC""",
        sid,
        now - proactive_review.WEEK,
    ):
        pair = followup_state.pair(r["topic"])
        if any(k[:2] == pair for k in topics):
            continue
        if valid_evidence(
            store,
            dict(sid=sid, mid=r["mid"], quote=r["content"], digest=r["source"]),
            {},
        ):
            topics[(*pair, "topic")] = dict(review=True)
    query = followup_state.canonical(text)
    who = re.search(followup_state.OTHERS, query)
    states = store.rows(
        """SELECT subject,topic,scope,state,until FROM followup_state f
        WHERE (until=0 OR until>?)
        AND (source_mid IS NULL OR EXISTS(SELECT 1 FROM messages WHERE id=f.source_mid AND sid=?))
        ORDER BY updated_at DESC""",
        now,
        sid,
    )
    for state in states:
        pair = state["subject"], state["topic"]
        scope = state["scope"]
        if pair[1] and pair[1] in query and (scope == "topic" or scope in scopes):
            if not any(k[:2] == pair and scope in ("topic", k[2]) for k in topics):
                topics[(*pair, scope)] = {}
    if who or re.search("我(?:的)?找工作", query):
        subject = who[0] if who else "我"
        topics = {k: v for k, v in topics.items() if k[0] == subject}
    named = {k: v for k, v in topics.items() if k[1] in query}
    choices = list((named or topics).items())[:2]
    if not choices:
        return _card("没有可核实的本会话跟进记录，无法还原当时原因。", actions, **facts)
    if len(choices) > 1:
        for n, ((subject, topic, scope), row) in enumerate(choices, 1):
            facts[f"候选 {n}"] = subject + " · " + _title(store, topic, "主题")
        return _card("有多个可能的跟进主题，请说明是谁、哪件事。", actions, **facts)
    (subject, topic, scope), row = choices[0]
    facts.update(主体=subject, 主题=_title(store, topic, "主题"))
    if row.get("review"):
        facts.update(来源="当前会话的主题来源仍有效")
    elif row:
        facts.update(来源="当前目标步骤仍有效", 变化时间=_time(row["stamp"]))
    if row.get("inbox"):
        facts["入箱时间"] = row["inbox"]
        summary = f"当时因目标步骤{row['kind']}而跟进，已入箱。"
    elif row.get("review"):
        summary = "这是本机回看主题，未找到主动投递记录。"
    else:
        summary = "没有可核实的入箱记录。"
    pairs = {(subject, topic)}
    if row.get("label"):
        pairs.add(followup_state.pair(row["label"]))
    matching = [
        r
        for r in states
        if (r["subject"], r["topic"]) in pairs and r["scope"] in ("topic", scope)
    ]
    if matching:
        state = next((r for r in matching if r["state"] == "blocked"), matching[0])
        label = dict(
            blocked="已停止跟进",
            done="已完成，停止跟进",
            paused="已暂停",
            clarify="暂停，待澄清",
        ).get(state["state"], "暂不跟进")
        summary += "当前" + label + "。"
        if state["until"]:
            facts["暂停至"] = _time(state["until"])
        actions[0]["label"] = "查看停止状态与恢复跟进"
    elif pairs & followup_state.muted(store, now):
        summary += "当前主题已屏蔽。"
    else:
        actions[0]["label"] = "查看主题，选择停止跟进"
    return _card(summary, actions, **facts)


def describe(store, sid, capability, text):
    """只返回帮助卡内容。目录名称、路径和观察时刻由公共入口补齐。"""
    reader, table, target = {
        "notifications.reminders": (_reminders, "jobs", "rhythm"),
        "goals.resume": (_goals, "jobs", "goals"),
        "proactive.followup": (_proactive, "proactive_trial", "proactive"),
    }[capability]
    if (sid and not store.rows(ORDINARY + " AND s.id=?", sid)) or not store.rows(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        table,
    ):
        return _card(
            "当前会话没有可核实的记录。", [dict(id=target, label="查看功能入口")]
        )
    return reader(store, sid, text, time.time())
