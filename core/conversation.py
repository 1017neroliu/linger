"""一条可见对话，按目标隔离项目执行历史。"""

import re
import secrets
from datetime import datetime, timedelta
from fastapi import HTTPException

from core import agenda, decision_events
from core import notification_policy as policy, receipts, experience, session_root

SCHEMA = (
    agenda.SCHEMA
    + """
CREATE TABLE IF NOT EXISTS notification_days(
 day TEXT PRIMARY KEY, digests INTEGER, ordinary INTEGER, work INTEGER, reminders INTEGER);
CREATE TABLE IF NOT EXISTS reduced_notifications(id INTEGER PRIMARY KEY, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS conversation_projects(
 parent INTEGER NOT NULL, child INTEGER PRIMARY KEY, project TEXT, direct INTEGER,
 UNIQUE(parent,project,direct));
CREATE TABLE IF NOT EXISTS conversation_focus(parent INTEGER PRIMARY KEY,child INTEGER);
CREATE TRIGGER IF NOT EXISTS sync_project_archive AFTER UPDATE OF archived ON session_flags BEGIN
 UPDATE session_flags SET archived=new.archived WHERE sid IN (SELECT child FROM conversation_projects WHERE parent=new.sid);
END;
CREATE TRIGGER IF NOT EXISTS init_project_archive AFTER INSERT ON session_flags BEGIN
 UPDATE session_flags SET archived=new.archived WHERE sid IN (SELECT child FROM conversation_projects WHERE parent=new.sid);
END;
"""
)
TABLES = {
    "reminder_occurrences",
    "reminder_delivery",
    "agenda_migrations",
    "conversation_projects",
    "conversation_focus",
    "reduced_notifications",
    "notification_days",
}


def parent(db, sid):
    row = db.execute(
        "SELECT parent FROM conversation_projects WHERE child=?", (sid,)
    ).fetchone()
    return row[0] if row else sid


def binding(db, sid):
    return db.execute(
        """SELECT p.sid,p.project,p.session,d.path,d.single FROM pi_sessions p LEFT JOIN pi_paths d ON d.sid=p.sid WHERE p.sid=?""",
        (sid,),
    ).fetchone()


def current(db, sid):
    row = db.execute(
        "SELECT child FROM conversation_focus WHERE parent=?", (sid,)
    ).fetchone()
    return binding(db, row[0] if row else sid)


def activate(db, sid, child):
    db.execute("INSERT OR REPLACE INTO conversation_focus VALUES(?,?)", (sid, child))


def branch(db, sid, key, target, legacy=None):
    """旧项目首次转为统一对话时保留原对话号、消息号与 Pi 会话文件。"""
    direct = int(bool(target))
    row = db.execute(
        "SELECT child FROM conversation_projects WHERE parent=? AND project=? AND direct=?",
        (sid, key, direct),
    ).fetchone()
    if row:
        return binding(db, row[0])
    with db:
        db.execute("BEGIN IMMEDIATE")
        child = db.execute("INSERT INTO sessions(title) VALUES('项目上下文')").lastrowid
        db.execute(
            "INSERT INTO conversation_projects VALUES(?,?,?,?)",
            (sid, child, key, direct),
        )
        db.execute(
            "INSERT INTO session_flags(sid,archived) SELECT ?,coalesce((SELECT archived FROM session_flags WHERE sid=?),0)",
            (child, sid),
        )
        if legacy:
            db.execute("UPDATE pi_sessions SET sid=? WHERE sid=?", (child, sid))
            for table in (
                "pi_paths",
                "messages",
                "response_feedback",
                "project_turns",
                "pi_usage",
                "topic_pause",
                "progress_entries",
            ):
                db.execute(f"UPDATE {table} SET sid=? WHERE sid=?", (child, sid))
            activate(db, sid, child)
        else:
            db.execute(
                "INSERT INTO pi_sessions VALUES(?,?,?)",
                (child, key, secrets.token_hex(16)),
            )
            if target:
                db.execute(
                    "INSERT INTO pi_paths VALUES(?,?,?)",
                    (child, str(target.path), bool(target.single)),
                )
    return binding(db, child)


def route(store, sid, text, *, turn=None):
    if turn is None:
        from core.intent import interpret
        turn = interpret(text, store=store, sid=sid)
    if turn.guarded or turn.setting:
        return "", None
    from pi_bridge import paths, workspace

    if (
        re.search(r"[一-龥]/[一-龥]", text)
        and not re.search(r"(?:^|\s|[「“`])~?/[a-zA-Z0-9一-龥]", text)
        and not re.search(r"/(?:home|srv|tmp|opt|var|mnt)/", text)
    ):
        return "", None
    if text.startswith(
        (
            "/目录 ",
            "/授权目录 ",
            "/命令 ",
            "/写入 ",
            "/执行 ",
            "/临时工具 ",
            "/运行技能 ",
        )
    ) or re.fullmatch(r"(?:ls|pwd|date|find|grep)(?:\s+.*)?", text):
        return "", None
    if not text.startswith("/") and re.search(
        r"^(?:请|帮我)?(?:今天|明天|后天|每天|每周|以后|提醒我|请记住|记住).*(?:提醒我|别打扰|偏好|代码时|分析时)",
        text,
    ):
        return "", None
    try:
        target = paths.from_message(store, text, defer=True)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if target:
        return target.key, target
    if text.startswith("/") and not text.startswith(("/项目 ", "/改进 ")):
        return "", None
    if re.search("不要访问|别读|不读文件|不要改|不看代码|只聊天|不要打开", text):
        return "", None
    try:
        if setting(text):
            return "", None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if re.search(
        r"^(今天|明天|后天|每周|每天|以后|提醒我|请记住|记住|我喜欢|我希望|别打扰|现在几点|你好)",
        text,
    ):
        return "", None
    configured = workspace.projects(store.root)
    code = re.search(
        r"源代码|源码|代码|项目的架构|项目的结构|项目怎么|修复|调试|编译|跑.{0,4}测试|写测试|单元测试|重构|项目结构|项目架构|项目入口|这个项目|这个目录|这份文件|这个文件|该项目|这个仓库|git diff|README|\.py\b|\.js\b",
        text,
        re.I,
    )
    previous = current(store.db, sid)
    named_self = re.search(
        r"(?:灵儿|linger)(?:的)?(?:项目|源码|代码|仓库|程序)|(?:分析|阅读|检查|修复|重构|看看|研究|优化|开发)(?:一下)?(?:灵儿|linger)|\blinger\b",
        text,
        re.I,
    )
    if named_self and re.search("查看|看看|阅读|分析|检查|修复|优化|开发|梳理", text):
        code = True
    if text.startswith(("/项目 ", "/改进 ")) or (
        code and (named_self or (not previous and re.search("灵儿|你自己", text)))
    ):
        key = next((k for k, v in configured.items() if v == workspace.BASE), None)
        if not key:
            raise HTTPException(400, "请在问题里指定服务器项目路径")
        return key, None
    for key, path in configured.items():
        if (
            (code or re.search("项目|仓库|目录", text))
            and len(path.name) > 1
            and path.name.casefold() in text.casefold()
        ):
            return key, None
    if not previous:
        return "", None
    if re.fullmatch(r"(?:请|那就)?(?:继续|接着来|继续吧|接着做)[。！!]*", text):
        last = store.db.execute(
            "SELECT sid FROM messages WHERE (sid=? OR sid IN (SELECT child FROM conversation_projects WHERE parent=?)) AND role='user' ORDER BY id DESC LIMIT 1",
            (sid, sid),
        ).fetchone()
        code = bool(last and last[0] == previous["sid"])
    if previous["path"] and re.search(r"上一级目录|父目录|上层目录", text):
        raise HTTPException(
            400, "超出授权根目录。请用 /目录 加上一级目录的绝对路径重新授权"
        )
    if previous["path"] and re.search(
        r"本目录|工作目录|当前目录|列出文件|查找文件|搜索文件|终端执行|^(?:ls|pwd|date|find|grep)\b",
        text,
    ):
        code = True
    if not code and not re.search(
        r"^(?:帮我|请|那就|再)?(?:把它改|它是怎么|它怎么|帮我改|继续(?:核对|检查|开发|分析|修改|排查|测试|刚才的项目|刚才的代码)|帮我修一下|修复一下|跑下测试|看看它|看看这个|这个脚本|这里的逻辑|它有什么问题|接着改|改一下|修一下|运行测试|它的(?:入口|实现|架构|依赖)|怎么启动|怎么运行)",
        text,
    ):
        return "", None
    if previous["path"]:
        try:
            target = paths.PendingTarget(
                paths.permitted_path(previous["path"], store.root),
                bool(previous["single"]),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if target.key != previous["project"] or target.single != bool(
            previous["single"]
        ):
            raise HTTPException(409, "项目已变化，请重新指定路径")
    return previous["project"], target


def address_question(text):
    # 判断请求的主体和对象，排除命令式称呼写入。
    if not re.search(r"称呼|叫我|唤我|喊我|如何叫|怎么叫|昵称|叫法|对我的称谓", text):
        return False
    return bool(
        re.search(r"什么|怎(?:么|样)|如何|哪个|哪种|记得|忘了|是啥|[?？]|吗$", text)
    )


def setting(text, now=None):
    """仅处理明确、可确定的表述，其他请求保留普通对话。"""
    now = now or datetime.now()
    text = re.sub(
        r"^(?:灵儿|Linger)[，, ]+", "", text.strip().rstrip("。！!"), flags=re.I
    )
    if re.fullmatch(r"(?:查看|看看)?(?:最近|近七天|这周)?(?:的)?通知统计[？?]?", text):
        return "notification_stats", {}
    if text.startswith("今天") and policy.feedback(text[2:].lstrip("，, ")):
        return "reduce_notifications", {"duration": "today"}
    address = re.fullmatch(
        r"(?:请|麻烦你|记住[，, ]*)?(?:以后|从现在开始|今后)?(?:请|就)?(?:叫我|称呼我为?|把(?:我的)?称呼改成|我的称呼是)\s*[「“]?([\w·.-]{1,32})[」”]?",
        text,
    )
    if address and not re.match(r"什么|啥|怎么|谁|吗|什么名字", address[1]):
        return "address", dict(address=address[1])
    if match := re.fullmatch(r"(?:查看)?偏好\s*#?(\d{1,9})\s*(?:的)?来源[?？]?", text):
        return "rule_source", dict(id=int(match[1]))
    if text in ("撤销目录授权", "取消目录授权", "/撤销目录授权"):
        return "detach", {}
    if text in ("撤销称呼修改", "恢复上一次称呼", "撤销上次称呼", "撤销称呼"):
        return "undo_address", {}
    if re.fullmatch(
        r"(?:查看称呼|我的称呼(?:是什么)?|你(?:应该|该)?(?:怎么称呼我|叫我什么)|我让你叫我什么)[?？]?",
        text,
    ):
        return "address_info", {}
    if re.fullmatch(
        r"(?:你(?:现在|到底)?(?:能用|有哪些|有什么|可以用)哪些?工具|你有哪些工具|工具清单|查看可用工具|/能力)[?？]?",
        text,
    ):
        return "capability_info", {}
    if policy.feedback(text):
        return "reduce_notifications", {}
    if text in ("恢复通知节奏", "恢复原来的通知节奏", "结束临时降频"):
        return "restore_notifications", {}
    text = (
        text.rstrip("?？")
        if re.match(
            "^(今天|明天|查看|当前|现在|刚才|我).*(安排|提醒|日程|偏好|项目)", text
        )
        and "提醒我" not in text
        else text
    )
    if re.search(r"[?？]|比如|假设|举例|如果|示例|怎么设置", text):
        return None
    if re.fullmatch(
        r"(?:查看|看看|列出)?(?:我的|当前)?(?:所有|全部)?(?:提醒列表|已设提醒|待办提醒|有哪些提醒|提醒有哪些|所有提醒)",
        text,
    ):
        return "agenda", dict(offset=-1)
    if re.fullmatch(
        r"(?:看看|查看|列出)?(?:我|我的)?(?:已保存的|当前)?(?:偏好设置|偏好列表|有哪些偏好|偏好有哪些)",
        text,
    ):
        return "preferences", {}
    if re.fullmatch(
        r"(?:忘掉|解除|取消|清除|退出|不再使用)(?:刚才的|当前的|当前|这个)?项目(?:关联|上下文)?",
        text,
    ):
        return "detach", {}
    m = re.fullmatch(
        r"(?:帮我|请)?(?:取消|删除|停止|停用)(?:一下)?(?:第)?(提醒|偏好)\s*(?:#|编号)?\s*(\d{1,9})号?",
        text,
    )
    if m:
        return ("cancel_reminder" if m[1] == "提醒" else "disable_rule"), dict(
            id=int(m[2])
        )
    if re.fullmatch(
        r"(?:当前|现在|刚才)(?:关联的|是哪个|在哪个|的)?项目(?:是什么|是哪个|在哪|路径)?[?？]?",
        text,
    ):
        return "project_status", {}
    original = text
    text = agenda.numbers(original)
    offset = agenda.query_day(text, now)
    if offset is not None:
        return "agenda", {"offset":offset, **({"specific_day":True} if offset == -1 else {})}
    m = re.fullmatch(
        r"(?:以后)?(?:每天|一天)(?:最多|只)?(?:主动)?提醒我?(\d{1,2})次", text
    )
    if m:
        if int(m[1]) > 30:
            raise ValueError("每天主动提醒最多 30 次")
        return "cap", dict(cap=int(m[1]))
    m = re.fullmatch(
        r"(?:请|帮我)?(?:每天|以后)?(晚上|下午|凌晨)?(\d{1,2})点(?:到|至|[-~])(?:次日|第二天)?(早上|上午|凌晨)?(\d{1,2})点[，, ]*(?:不要打扰我?|别打扰我?|保持安静|静默|免打扰|不要提醒我?)",
        text,
    )
    if m:
        start, end = agenda.hour(m[1], m[2]), agenda.hour(m[3], m[4])
        if start == end:
            raise ValueError("请说明不同的静默开始和结束时间")
        return "quiet", dict(start=start, end=end)
    change = agenda.parse(original, now)
    if change:
        return change
    m = re.fullmatch(
        r"(?:请记住[，, ]*)?以后(?:请|在)?(技术分析|写代码|编程|写作|推荐|回复|回答|总结)(?:的时候|时)?[，, ]*(.{2,220})",
        original,
    )
    if m:
        return "preference", dict(
            scene={"写代码": "编程", "回复": "全局", "回答": "全局"}.get(m[1], m[1]),
            rule=m[2],
        )
    return None


@decision_events.tracked
async def configure(run, text, *, suggestion=None):
    import asyncio
    from agent import Declined, APPROVAL_TIMEOUT
    from jobs import Job

    change = (
        (getattr(getattr(run, "turn", None), "setting", None) or setting(text))
        if suggestion is None
        else policy.inferred_change(text, suggestion)
    )
    if not change:
        return None
    kind, values = change
    store = run.store
    db = store.db
    if kind in ("supply_time", "move"):
        change = agenda.followup(store, run.sid, kind, values, datetime.now())
        if not change:
            return None
        kind, values = change
    if any(store.clean(str(v)) != str(v) for v in values.values()):
        raise ValueError("请移除敏感信息")
    if kind == "clarify_time":
        return f"请补充 {values['day']} 的提醒时间（24 小时制）：「{values['text']}」"
    if kind == "capability_info":
        from agent import capability_summary

        return capability_summary(run)
    if kind == "address_info":
        from identity import UserProfile

        return UserProfile(store).describe()
    if kind == "notification_stats":
        row = policy.state(db)
        now = datetime.now()
        summary = policy.history(db, row, now)[0]
        if row["until"] > now.timestamp():
            summary += (
                f"临时调整至 {datetime.fromtimestamp(row['until']):%m-%d %H:%M}。"
            )
        return summary + f"基础上限为每天 {row['cap']} 次。"
    if kind == "project_status":
        record = current(db, run.sid)
        if not record:
            return "这段对话还没有关联项目。直接发文件或目录路径即可。"
        from pi_bridge.workspace import projects

        path = record["path"] or projects(store.root).get(record["project"])
        return (
            "当前关联的项目范围是 " + str(path) + "。写回文件和扩展范围仍需确认。"
            if path
            else "原项目已不可用，请重新指定路径。"
        )
    if kind == "rule_source":
        from identity import UserProfile
        return UserProfile(store).preference_source(values["id"])
    if kind == "preferences":
        from identity import UserProfile

        rows = UserProfile(store).preferences()[:30]
        return (
            "已启用的偏好（可说“停用偏好 #编号”或“偏好 #编号 来源”）\n"
            + "\n".join(
                f"#{r['id']} · {r['scene']} · {store.clean(r['rule'])}" for r in rows
            )
            if rows
            else "暂无启用的场景偏好。"
        )
    if kind == "agenda" and values["offset"] == -1 and not values.get("specific_day"):
        rows = agenda.upcoming(store)
        return (
            "近期提醒（可说“取消提醒 #编号”）\n"
            + "\n".join(
                f"#{r['id']} · {datetime.fromtimestamp(r['due']):%m-%d %H:%M} · {store.clean(r['text'])}"
                for r in rows
            )
            if rows
            else "暂无已安排的提醒。"
        )
    if kind == "agenda":
        day = datetime.now().date() + timedelta(days=values["offset"])
        return agenda.describe(store, day)
    if kind in ("address", "undo_address"):
        from identity import UserProfile

        profile = UserProfile(store)
        before = profile.current.address_revision
        if kind == "undo_address":
            if not profile.history:
                return "没有可撤销的称呼修改。"
            values["address"] = profile.history[-1]["before"]
        if values["address"] == profile.current.address:
            return profile.describe()
        detail = {
            "原称呼": profile.current.address or "未设置",
            "新称呼": values["address"] or "清空",
            "范围": "设置、所有新旧会话和记忆检索。可说“撤销称呼修改”。",
        }
    elif kind == "detach":
        previous = current(db, run.sid)
        if not previous:
            return "当前没有关联的项目。"
        detail = {
            "影响": "撤销当前会话的目录授权、文件列表和项目关联。保留历史记录，设置中的可信目录不变。"
        }
    elif kind == "cancel_reminder":
        before = db.execute(
            "SELECT text,due,cron FROM jobs WHERE id=? AND kind='reminder' AND status='等待中'",
            (values["id"],),
        ).fetchone()
        if not before:
            return "未找到该编号的待执行提醒。"
        detail = {
            "编号": values["id"],
            "内容": store.clean(before["text"]),
            "下次": agenda.display(before["due"]),
            "范围": "取消后续所有重复" if before["cron"] else "取消一次提醒",
        }
    elif kind == "disable_rule":
        experience.invalidate(store)
        before = db.execute(
            "SELECT scene,rule,revision FROM preferences WHERE id=? AND enabled=1",
            (values["id"],),
        ).fetchone()
        if not before:
            return "未找到该编号的启用偏好。"
        detail = {"场景": before["scene"], "偏好": store.clean(before["rule"])}
    elif kind in ("reduce_notifications", "restore_notifications"):
        row = policy.state(db)
        before = policy.snapshot(row)
        today = values.get("duration") == "today"
        proposed = datetime.now()
        detail = policy.proposal(
            db, row, proposed, kind == "restore_notifications", today
        )
        if isinstance(detail, str):
            return detail
        if suggestion is not None:
            detail = {"根据本轮反馈": store.clean(suggestion["quote"]), **detail}
    elif kind == "cap":
        before = db.execute("SELECT cap FROM rhythm").fetchone()[0]
        detail = {
            "每日主动通知上限": values["cap"],
            "影响": "收件箱仍会保留消息，不会取消已安排的任务。",
        }
    elif kind == "quiet":
        before = tuple(db.execute("SELECT start,end FROM rhythm").fetchone())
        if before == (values["start"], values["end"]):
            return "当前静默时段已经符合你的要求。"
        detail = {
            "每天静默": f"{values['start']:02d}:00 至 {values['end']:02d}:00（服务当地时间）",
            "影响": "静默期间保留收件箱，不主动弹出提示。已安排的任务照常执行。",
        }
    elif kind == "preference":
        experience.invalidate(store)
        lookup = "SELECT id,revision,enabled FROM preferences WHERE rule=? AND scene=?"
        key = (values["rule"], values["scene"])
        before = db.execute(lookup, key).fetchone()
        if before and before["enabled"]:
            return f"偏好 #{before['id']} 已启用，无需重复保存。"
        mid = db.execute(
            "SELECT max(id) FROM messages WHERE sid=? AND role='user'", (run.sid,)
        ).fetchone()[0]
        detail = {
            "适用场景": values["scene"],
            "偏好": values["rule"],
            "影响": "匹配时发送给所选模型，可在「经验与近况」停用。",
        }
    elif kind == "reschedule":
        detail = {
            "编号": values["id"],
            "内容": values["text"],
            "原定时间": agenda.display(values["before"]),
            "改到": agenda.display(values["due"]),
        }
    elif kind == "repeat":
        minute, h, _, _, day = values["cron"].split()
        label = "每天" if day == "*" else "每周" + "日一二三四五六"[int(day)]
        first_due = agenda.next_due(values["cron"], datetime.now().timestamp())
        detail = {
            "首次": agenda.display(first_due),
            "提醒时间": f"{label} {int(h):02d}:{int(minute):02d}（服务当地时间）",
            "内容": values["text"],
            "重复": "持续到你取消，任务中心可管理",
        }
    else:
        detail = {
            "提醒时间": agenda.display(values["due"]),
            "内容": values["text"],
        }
    if kind in ("reminder", "repeat", "reschedule"):
        detail["提醒渠道"] = policy.reminder_channel(policy.state(db))
    run.send("state", "等待确认")
    operation = (
        receipts.operation_id()
        if kind in ("reminder", "repeat", "reschedule")
        else None
    )
    accepted = False
    try:
        accepted = await decision_events.ask(
            run, dict(tool=kind, args=detail, operation=operation), APPROVAL_TIMEOUT
        )
        if not accepted:
            raise Declined("已取消，没有更改")
    except asyncio.TimeoutError:
        raise Declined("确认超时，没有更改") from None
    finally:
        if kind == "preference" and not accepted:
            with db:
                db.execute("BEGIN IMMEDIATE")
                experience.retire_source(store, f"m{mid}")
    decision_events.start(kind)
    if kind in ("address", "undo_address"):
        current_profile = UserProfile(store)
        if current_profile.current.address_revision != before:
            raise ValueError("称呼已变化，请重新确认")
        current_profile.save(
            current_profile.current.model_copy(update=values), f"对话 #{run.sid}"
        )
        run.send("identity", None)
        return UserProfile(store).describe()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if kind == "detach":
            if tuple(current(db, run.sid) or ()) != tuple(previous):
                raise ValueError("项目关联已变化，请重新确认")
            session_root.revoke(store, run.sid)
            run.send("clear_file_choices", None)
            db.execute(
                "DELETE FROM conversation_focus WHERE parent=? AND child=?",
                (run.sid, previous["sid"]),
            )
            answer = "已解除项目关联，聊天记录保留。"
        elif kind == "reschedule":
            previous = receipts.begin(db, operation, run.sid, kind, values)
            if previous is not None:
                return previous
            if not agenda.reschedule(db, values['id'], values['text'], values['before'], values['due']):
                raise ValueError("提醒已变化或时间已过，请重新确认")
            answer = f"已将提醒 #{values['id']} 改到 {detail['改到']}。"
            receipts.finish(db, operation, answer)
        elif kind == "cancel_reminder":
            if not db.execute(
                "UPDATE jobs SET status='已取消' WHERE id=? AND kind='reminder' AND status='等待中' AND text=? AND due=? AND cron=?",
                (values["id"], *before),
            ).rowcount:
                raise ValueError("提醒已变化，请重新确认")
            answer = f"已取消提醒 #{values['id']}。"
        elif kind == "disable_rule":
            try:
                experience.save_preference(
                    store,
                    experience.Preference(
                        id=values["id"], enabled=False, **dict(before)
                    ),
                )
            except HTTPException as exc:
                raise ValueError(exc.detail) from exc
            answer = f"已停用偏好 #{values['id']}。"
        elif kind in ("reduce_notifications", "restore_notifications"):
            now = datetime.now()
            if policy.snapshot(policy.state(db)) != before:
                raise ValueError("通知设置已变化，请重新确认")
            if kind == "restore_notifications":
                if before[-1] <= now.timestamp():
                    decision_events.finish(kind, "expired")
                    return "临时调整已到期。"
                db.execute("DELETE FROM reduced_notifications WHERE id=1")
                answer = "已恢复原来的通知节奏。"
            else:
                if today and now.date() != proposed.date():
                    raise ValueError("日期已变化，请重新确认")
                until = policy.expiry(now, today)
                db.execute(
                    "INSERT OR REPLACE INTO reduced_notifications VALUES(1,?)",
                    (until.timestamp(),),
                )
                answer = f"到 {until:%m-%d %H:%M} 前，主动摘要每天最多一次，工作日 09:00–18:00 只提示定时提醒。说“恢复通知节奏”可提前结束。"
        elif kind == "cap":
            if not db.execute(
                "UPDATE rhythm SET cap=? WHERE cap=?", (values["cap"], before)
            ).rowcount:
                raise ValueError("提醒设置已变化，请重新确认")
            answer = f"每天最多主动通知 {values['cap']} 次。"
        elif kind == "quiet":
            if not db.execute(
                "UPDATE rhythm SET start=?,end=? WHERE start=? AND end=?",
                (values["start"], values["end"], *before),
            ).rowcount:
                raise ValueError("静默时段已变化，请重新核对")
            answer = "已设置每天静默时段，" + detail["每天静默"] + "。"
        elif kind == "preference":
            if db.execute(lookup, key).fetchone() != before:
                raise ValueError("偏好已变化，请重新确认")
            pref = experience.Preference(
                **values,
                id=before["id"] if before else 0,
                revision=before["revision"] if before else 0,
            )
            try:
                experience.save_preference(store, pref, confirmed_source=f"m{mid}")
            except HTTPException as exc:
                raise ValueError(exc.detail) from exc
            answer = f"已记下{values['scene']}偏好：{values['rule']}。"
        else:
            if not operation:
                raise ValueError("未知对话设置")
            previous = receipts.begin(db, operation, run.sid, kind, values)
            if previous is not None:
                return previous
            if kind == "repeat" and store.rows(
                "SELECT id FROM jobs WHERE kind='reminder' AND cron=? AND text=? AND status IN ('等待中','运行中')",
                values["cron"],
                values["text"],
            ):
                return receipts.finish(
                    db, operation, "已有相同的重复提醒，没有重复创建。"
                )
            if kind == "repeat" and first_due <= datetime.now().timestamp():
                raise ValueError("首次提醒时间已过，请重新确认")
            result = run.jobs.create(Job(sid=run.sid, kind="reminder", **values))
            answer = (
                f"已安排提醒 #{result['id']}，{detail['提醒时间']}，{values['text']}。"
            )
            receipts.finish(db, operation, f"已安排提醒 #{result['id']}")
        store.audit(run.sid, "对话设置 · " + kind, "已确认")
    return answer
