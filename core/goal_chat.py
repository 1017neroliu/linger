"""仅处理明确的目标指令，不将自由对话的同意解释为授权。"""

import json
import re
from datetime import date, datetime, timedelta

from core import goal_service as goals

DAYS = "一二三四五六日"
COMMANDS = {
    "继续上次": "continue",
    "继续上次的事": "continue",
    "接着做": "continue",
    "上次到哪了": "status",
    "上次到哪儿了": "status",
    "先放一下": "pause",
    "先放放": "pause",
    "已经交了": "done",
    "演示取消了": "cancel",
    "取消目标": "cancel",
    "确认改期": "confirm_date",
    "确认调整提醒": "confirm_reminders",
    "不改了": "reject",
    "不调整提醒": "reject",
    "生成计划和初稿": "generate",
    "性能": "generate",
    "实施周期": "generate",
}


def weekday(day, following=False, previous=""):
    today = date.today()
    if not day:
        index = date.fromisoformat(previous).weekday() if previous else today.weekday()
    else:
        index = DAYS.index(day.replace("天", "日"))
    delta = index - today.weekday()
    return (
        today + timedelta(days=delta + 7 if following or delta < 0 else delta)
    ).isoformat()


def stamp(t):
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")


def describe(g, action):
    result = f"「{g['title']}」{g['status']} · {g['evidence']}。"
    if action == "cancel":
        return (
            result
            + "已停止跟进。仍有效的独立提醒："
            + (
                "；".join(
                    f"#{j['id']} {j['text']} {stamp(j['due'])}" for j in g["reminders"]
                )
                or "无"
            )
            + "。可在任务中心单独处置。"
        )
    if g.get("invalid"):
        return "目标来源已失效，请先核实。"
    if g["status"] in goals.CLOSED:
        return result
    if action == "confirm_reminders":
        return result + "独立提醒已改期。"
    if g["pending"] or g["changes"]:
        diff = "；".join(
            f"#{j['id']} {j['text']} {stamp(j['before'])} → {stamp(j['after'])}"
            for j in g["changes"]
        )
        if g["pending"]:
            return (
                result
                + f"验收日 {g['due_at'] or '未定'} → {g['pending']}。保留初稿，旧日期建议失效。独立提醒另行确认：{diff or '无可调整项'}。回复“确认改期”或“不改了”。"
            )
        result += f"验收日 {g['due_at']}。独立提醒尚未变更：{diff}。回复“确认调整提醒”或“不调整提醒”。"
    if action == "generate":
        result += (
            "\n三步计划："
            + " → ".join(x["title"] + "（" + x["acceptance"] + "）" for x in g["steps"])
            + "。"
            + g["limit"]
            + "。"
        )
    if g["due_at"] and not g["changes"]:
        result += "验收日 " + g["due_at"] + "。"
    if g["version"]:
        result += (g["focus"] + "演示" if g["focus"] else "") + "初稿可在产物页编辑。"
    if g["gap"] and g["changes"]:
        result += f"仍缺{g['gap']}。可先核对初稿中的占位项。"
    return result + g["step"]


def handle(store, sid, mid, text):
    command = text.strip().rstrip("。！!？?").removesuffix("，谢谢")
    command = {
        "咱接着弄吧": "接着做",
        "演示进度咋样了": "上次到哪了",
        "不演示了，谢啦": "演示取消了",
    }.get(command, command)
    command = re.sub(r"^演示(?:往后挪到|改到|改)下(?:礼拜|周)", "改到下周", command)
    demo = re.fullmatch(
        r"(下?)周([一二三四五六日天])给客户演示[，, ]+帮我准备(?:[，, ]+(?:别|不要)联系客户)?",
        command,
    )
    move = re.fullmatch(
        r"改(?:到)?下周([一二三四五六日天]?)(?:[，, ]+(性能数据)还没来)?", command
    )
    choice = re.fullmatch(r"(?:选)?第?([一二12])个?", command)
    if not (demo or move or choice or command in COMMANDS):
        return None
    try:
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            if demo:
                question = "这次更想证明性能还是实施周期？"
                old = store.rows(
                    "SELECT id FROM goals WHERE sid=? AND plan=? AND done=0", sid, text
                )
                if old:
                    return describe(goals.read(store, old[0]["id"]), "status")
                goals.register(
                    store,
                    sid,
                    "客户演示",
                    text,
                    "md",
                    mid,
                    weekday(demo[2], bool(demo[1])),
                    question,
                )
                return (
                    "不会联系客户。"
                    + question
                    + "回复“性能”或“实施周期”，我会在本机生成三步计划和可编辑初稿，费用 0 元。"
                )
            selected = None
            if choice:
                row = db.execute(
                    "SELECT * FROM goal_choices WHERE sid=?", (sid,)
                ).fetchone()
                if not row or store.rows(
                    "SELECT 1 FROM messages WHERE role='user' AND sid=? AND id>? AND id<?",
                    sid,
                    row["mid"],
                    mid,
                ):
                    return None
                command = row["command"]
                selected = json.loads(row["choices"])[int(choice[1] in "二2")]
                db.execute("DELETE FROM goal_choices WHERE sid=?", (sid,))
                move = re.fullmatch(
                    r"改(?:到)?下周([一二三四五六日天]?)(?:[，, ]+(性能数据)还没来)?",
                    command,
                )
            action = "propose" if move else COMMANDS[command]
            focus = command if command in ("性能", "实施周期") else ""
            rows = store.rows(
                """SELECT g.id,g.sid,g.title,coalesce(s.revision,0) revision,s.status FROM goals g
                LEFT JOIN goal_state s ON s.goal=g.id WHERE g.done=0 AND NOT EXISTS
                (SELECT 1 FROM session_flags f WHERE f.sid=g.sid AND f.archived=1) ORDER BY g.id DESC"""
            )
            if selected:
                rows = [x for x in rows if [x["id"], x["revision"]] == selected]
                if not rows:
                    return "目标状态已变化，请重新选择。"
            else:
                context = db.execute(
                    "SELECT goal FROM goal_context WHERE sid=?", (sid,)
                ).fetchone()
                local = [x for x in rows if x["sid"] == sid]
                if context and not local:
                    local = [x for x in rows if x["id"] == context["goal"]]
                if local:
                    rows = local
                elif action not in ("continue", "status") or store.rows(
                    "SELECT 1 FROM goals WHERE sid=?", sid
                ):
                    return None
            if focus:
                rows = [x for x in rows if x["status"] == "待澄清"]
            if command == "演示取消了":
                rows = [x for x in rows if "演示" in x["title"]]
            if not rows:
                return None
            if len(rows) > 1:
                options = rows[:2]
                db.execute(
                    "INSERT OR REPLACE INTO goal_choices VALUES(?,?,?,?)",
                    (
                        sid,
                        json.dumps([[x["id"], x["revision"]] for x in options]),
                        command,
                        mid,
                    ),
                )
                return (
                    "请选择目标："
                    + "；".join(f"{n}. {x['title']}" for n, x in enumerate(options, 1))
                    + "。回复 1 或 2。"
                )
            g = goals.read(store, rows[0]["id"])
            if selected or g["sid"] != sid:
                db.execute(
                    "INSERT OR REPLACE INTO goal_context VALUES(?,?)", (sid, g["id"])
                )
            if action == "continue":
                action = "resume" if g["status"] == "暂停" else "status"
            if action in (
                "confirm_date",
                "confirm_reminders",
                "reject",
            ) and not store.rows(
                "SELECT 1 FROM goal_previews WHERE sid=? AND goal=? AND revision=?",
                sid,
                g["id"],
                g["revision"],
            ):
                return "当前方案未在本会话核对或已变化，请先问“上次到哪了”。"
            if action != "status":
                g = goals.apply(
                    store,
                    g,
                    action,
                    due=weekday(move[1], True, g["due_at"]) if move else "",
                    gap=move[2] if move else "",
                    focus=focus,
                )
            db.execute(
                "INSERT INTO goal_turns VALUES(?,?,?)", (mid, g["id"], g["revision"])
            )
            if g["changes"] or g["pending"]:
                db.execute(
                    "INSERT OR REPLACE INTO goal_previews VALUES(?,?,?)",
                    (sid, g["id"], g["revision"]),
                )
            return describe(g, action)
    except ValueError as exc:
        return str(exc)
