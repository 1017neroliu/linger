"""旧 Chat 协议的本机解释。能力是本轮上限，批准仍由对应执行器校验。"""

import json
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

Task = Literal[
    "chat",
    "answer",
    "local",
    "project",
    "resume",
    "execution",
    "attachment",
    "draft",
    "changes",
    "reference",
    "discussion",
    "clarify",
    "analysis",
    "recommendation",
    "self_help",
]
Operation = Literal["respond", "local", "project", "tools", "attachment", "analysis"]
Restriction = Literal["no_tools", "no_network", "changes_only", "one_turn", "no_send"]
Confirmation = Literal["project", "tool_policy", "setting", "plan", "resolve"]


class TurnRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    task: Task
    subject: str = ""
    date: str = ""
    restrictions: frozenset[Restriction] = frozenset()
    operations: frozenset[Operation] = frozenset()
    confirmations: frozenset[Confirmation] = frozenset()
    reference: int = 0
    setting: tuple[str, dict] | None = None
    runtime: tuple[str, str]
    legacy: str

    @property
    def guarded(self):
        return not self.operations

    def allows_tool(self, name):
        if "no_tools" in self.restrictions or self.guarded:
            return False
        if "one_turn" in self.restrictions and name == "remember":
            return False
        if "no_network" in self.restrictions and name in (
            "search",
            "fetch",
            "mcp",
            "browse",
            "watch",
        ):
            return False
        return True

    def compare(self, store, sid):
        current = self.task if self.guarded else self.runtime[0]
        if self.legacy != current:
            store.audit(sid, "意图差异", f"{self.legacy} → {current}")


REFERENCE = re.compile(
    r"(?:就|那就|我)?(?:选|要|用)?(?:刚才|前面|上面|之前)?的?第([一二三四五六七八九十]|\d{1,2})(?:个|项|版|条|种)(?:方案)?(?:好|吧|不错|就行|展开说说)?[。！!？?]*"
)
DATE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}|(?:下|本|每)?周[一二三四五六日天]|今天|明天|后天|每天|\d+分钟后"
)
PERSON = re.compile(r"表弟|表妹|同事|朋友|哥哥|姐姐|弟弟|妹妹|爸爸|妈妈|他|她|我")
# 分开识别表达形式与限制，避免任务词覆盖同句中的禁止项。
DRAFT = re.compile(
    r"(?:先|只)(?:给我|帮我|给|列出|列|做|写|拟|出|提供|看)?(?:一份|个|一下)?(?:思路|方案|计划|草稿|提纲)"
)
STOP_ACTION = re.compile(
    r"(?:先别|别|不要|暂不|不用|禁止|请勿|无需)(?:直接|真的|实际|马上)?"
    r"(?:执行(?!其他|其它)|动手|操作|发送|发出|外发|联系|提交|派发|创建|落地|实施|运行|做(?:了|吧)?(?=$|[，。！,!])|发(?=$|[，。！,!]))"
)
CHANGES = re.compile(
    r"(?:差异|变化|变动|更新|不同)(?:了|时|后|的时候)?(?:才|再|就)(?:要|请)?(?:提醒|通知|告诉)"
    r"|(?:只在|仅在|只有)(?:有|出现|发生)?(?:变化|差异|变动|更新)(?:时|后)?(?:提醒|通知|告诉)"
    r"|(?:没|无)(?:有)?(?:变化|差异|变)(?:就)?(?:不要|别|不)(?:提醒|通知|打扰)"
)
ACTION = re.compile(
    "提醒|通知|发给|发送|派发|分头|并行|保存|写入|删除|创建|执行|记住|忘记|偏好|联网|搜索|修改"
)
COMPLEX = re.compile(
    r"(?:比较|对比|评估|权衡).{1,60}(?:风险|成本|优缺点|利弊).{0,40}(?:建议|取舍|推荐|选型|结论)"
)


def guard(text):
    if ACTION.search(text) and (
        re.match(
            r'(?:如果|假如|比如|举例|假设|难道|怎么可能|示例|转述|引用|[「“"‘])', text
        )
        or re.search(
            r'(?:说|问|写道|原话|举例)[：:， ]*[「“"‘]|(?:他|她|同事|朋友|表弟|表妹)(?:说|问|想要|让我)',
            text,
        )
    ):
        return "discussion", 0
    if CHANGES.search(text):
        return "changes", 0
    if DRAFT.search(text) or STOP_ACTION.search(text):
        return "draft", 0
    if match := REFERENCE.fullmatch(text):
        n = match[1]
        return "reference", int(n) if n.isdigit() else "零一二三四五六七八九十".index(n)
    if re.search(r"(?:算了|改口|说错了|改成|不对)[，, ]", text) and ACTION.search(text):
        return "clarify", 0
    return "", 0


def general_recommendation(text: str) -> bool:
    """普通选购追问可以用当前对话回答，明确检索、时效性或操作请求照常路由。"""
    return bool(
        len(text) <= 80
        and re.search(
            r"(?:有(?:什么|啥|没有)|怎么|能否|可以|帮我|给我)推荐|推荐(?:哪|几款|一款|一下)|哪款(?:好|合适)",
            text,
        )
        and not re.search(
            r"[/\n]|搜|查|联网|上网|官网|链接|报价|价格|多少钱|比价|最新|今天|实时|现货|最近|今年|来源|评测|文件|资料|提醒|记住|保存|写入|项目|源码|执行|设置|推送|新闻|点子|以后|每天|关闭|开启|不要|别再",
            text,
        )
    )


def interpret(text, *, mode="chat", store=None, sid=0):
    from core import conversation, experience, task_runtime

    legacy = task_runtime.legacy_decide(text)
    subject, date = PERSON.search(text.removeprefix("帮我")), DATE.search(text)
    restrictions = set()
    if task_runtime.NO_NETWORK.search(text):
        restrictions.add("no_network")
    if experience.exception(text) is not None:
        restrictions.add("one_turn")
    info = dict(
        subject=subject[0] if subject else "",
        date=date[0] if date else "",
        legacy=legacy[0],
        runtime=legacy,
        restrictions=restrictions,
    )
    task, number = guard(text) if mode not in ("answer", "resume") else ("", 0)
    if (
        mode == "chat"
        and store
        and sid
        and re.fullmatch(r"(?:请|那就)?(?:继续|接着来|继续吧|接着做)[。！!]*", text)
    ):
        if (
            len(
                store.rows(
                    "SELECT child FROM conversation_projects WHERE parent=? LIMIT 2",
                    sid,
                )
            )
            > 1
        ):
            task = "clarify"
    if task:
        from pi_bridge import paths

        if next(paths.candidates(text), None) is not None:
            task = "clarify"
        restrictions.add("no_tools")
        if task == "changes":
            restrictions.add("changes_only")
        if task == "draft":
            restrictions.add("no_send")
        info["runtime"] = ("直接回答", "本轮仅讨论或需澄清")
        return TurnRequest(
            task=task,
            reference=number,
            confirmations=(
                {"resolve"} if task in ("changes", "reference", "clarify") else set()
            ),
            **info,
        )
    if mode in ("answer", "resume"):
        restrictions.add("no_tools")
        return TurnRequest(task=mode, operations={"respond"}, **info)
    if mode != "chat":
        op, confirm = {
            "execution": ("tools", "plan"),
            "attachment": ("attachment", "tool_policy"),
            "project": ("project", "project"),
        }[mode]
        return TurnRequest(task=mode, operations={op}, confirmations={confirm}, **info)
    try:
        setting = conversation.setting(text)
    except ValueError:
        # 日程校验错误由原入口报告，不能转交模型执行。
        setting = None
    if text.startswith("/执行 "):
        return TurnRequest(
            task="execution", operations={"tools"}, confirmations={"plan"}, **info
        )
    if setting or text.startswith("/"):
        read = setting and setting[0] in (
            "agenda",
            "preferences",
            "project_status",
            "notification_stats",
            "address_info",
            "capability_info",
            "rule_source",
        )
        return TurnRequest(
            task="local",
            setting=setting,
            operations={"local"},
            confirmations=set() if read else {"setting"},
            **info,
        )
    if legacy[0] == "派发子任务" or (
        COMPLEX.search(text) and legacy[1] == "无明确多步依赖"
    ):
        info["runtime"] = (
            ("派发子任务", "多维比较与取舍") if legacy[0] != "派发子任务" else legacy
        )
        return TurnRequest(
            task="analysis", operations={"analysis"}, confirmations={"plan"}, **info
        )
    if legacy[0] == "直接回答" and general_recommendation(text):
        restrictions.add("no_tools")
        return TurnRequest(task="recommendation", operations={"respond"}, **info)
    return TurnRequest(
        task="chat",
        operations={"respond", "tools"},
        confirmations={"tool_policy"},
        **info,
    )


def from_chat(c, store=None, *, help_id=""):
    # 接续可携带复核过的计划，literal 是 answer_only 的更严格子集。
    modes = {
        "answer": c.literal or c.answer_only,
        "resume": bool(c.resume),
        "execution": bool(c.review or c.continuation),
        "project": bool(c.project),
        "attachment": bool(c.attachments),
    }
    selected = [name for name, enabled in modes.items() if enabled]
    if (
        len(selected) > 1
        or (c.length and not c.resume)
        or (c.project and c.simulate)
        or (c.origin_sid and c.server_path)
        or (c.unified and (c.origin_sid or c.server_path))
    ):
        raise HTTPException(400, "请求模式冲突，请只选择一种任务并核对续写参数")
    if help_id:
        return TurnRequest(task="self_help", operations={"respond"}, restrictions={"no_tools", "no_network"},
                           runtime=("直接回答", "本机帮助"), legacy="直接回答")
    turn = interpret(
        c.text.strip(), mode=selected[0] if selected else "chat", store=store, sid=c.sid
    )
    if turn.guarded and selected:
        raise HTTPException(400, "请求模式与本轮限制冲突，请先移除附加任务或材料")
    return turn


def clarification(turn, store, sid, mid):
    if turn.task == "changes":
        return "未创建提醒。可编辑定期分析，选择后台分析和重复执行，填写比较对象、频率并勾选“结果不变时静默”。普通提醒会每次触发。"
    if turn.task == "clarify":
        return (
            "请明确要继续的项目或改口后的完整要求。选定前不会读取项目资料或执行操作。"
        )
    if turn.task == "reference":
        row = store.db.execute(
            """SELECT m.id,m.role,m.content,d.card FROM messages m LEFT JOIN decisions d ON d.mid=m.id
            WHERE m.sid=? AND m.id<? AND m.role IN ('assistant','user','partial','error') ORDER BY m.id DESC LIMIT 1""",
            (sid, mid),
        ).fetchone()
        if row and row["role"] == "assistant":
            from memory.context import visible

            if not visible(store, sid, row):
                return "上一轮来源已失效，请重新提供选项。"
            if row["card"]:
                options = json.loads(row["card"]).get("options", [])
            else:
                pairs = re.findall(
                    r"^\s*(\d{1,2})[.、．)）]\s*([^\n]+)", row["content"], re.M
                )
                options = (
                    [s for _, s in pairs]
                    if [int(n) for n, _ in pairs] == list(range(1, len(pairs) + 1))
                    else []
                )
            if len(options) >= 2 and 1 <= turn.reference <= len(options):
                return f"第 {turn.reference} 项是「{store.clean(options[turn.reference-1])[:500]}」。仅确认所指，未执行或发送。"
        return "请贴出刚才的选项或写明选项名称。未执行或发送。"
    return ""
