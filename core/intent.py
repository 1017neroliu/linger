"""只解析用户刚输入的目标。预览不调用模型，不读文件内容，也不执行操作。"""

import re
from fastapi import HTTPException
from pydantic import BaseModel, Field
from .execution import LABELS, Execution, READS
from .turn_request import TurnRequest as TurnRequest, from_chat as from_chat, interpret as interpret, guard


class Request(BaseModel):
    goal: str = Field(default="", max_length=8000)
    scope: str = Field(default="", max_length=128)


NEGATIVE = re.compile(r"(?:不要|别|勿|不用|不需要|禁止|无需|不必|不想|暂不|不再)")
OUTPUT = re.compile(
    r"(?:写入|写到|另存为|另存到|保存为|保存到|存为|输出到|覆盖)\s*[「“《`\"]?([\w-][\w .-]{0,110}\.[a-zA-Z0-9]{1,8})(?![a-zA-Z0-9])"
)
QUOTED = re.compile(r"[「“《`\"]([\w-][\w .-]{0,119})[」”》`\"]")


def infer(goal, available):
    if guard(goal)[0]:
        return dict(goal=goal, operations=[], files=[], output="", warnings=["仅讨论或待澄清，未选择执行步骤"], receipts=[])
    operations = set()
    inputs = []
    outputs = []
    warnings = []
    for clause in re.split("[，,。！；;\\n]|(?:但是|然后|接下来|并且)", goal):
        if NEGATIVE.search(clause):
            continue
        for target in OUTPUT.findall(clause):
            if target not in outputs:
                outputs.append(target)
        rest = OUTPUT.sub("", clause)
        if re.search("回忆|回顾|之前的|上次|记忆中|历史对话|查记忆|以前的", rest):
            operations.add("回忆")
        if re.search("提醒我|设置提醒|创建提醒|安排提醒|记得提醒", rest):
            operations.add("提醒")
        if re.search(
            "保存.{0,6}报告|生成.{0,6}报告|整理.{0,5}报告|存到我的产物|保存到产物|生成产物",
            rest,
        ):
            operations.add("报告")
        if re.search("现在几点|当前时间|今天几号|查询时间", rest):
            operations.add("时间")
        # 先消耗完整引号与最长文件名，避免把「本周.md」同时识别为「周.md」。
        for name in QUOTED.findall(rest):
            if name in available and name not in inputs:
                inputs.append(name)
            elif "." in name and name not in available:
                warnings.append(f"未找到可用输入文件「{name}」")
        rest = QUOTED.sub(" ", rest)
        for name in sorted(available, key=len, reverse=True):
            if "." not in name:
                continue
            rest, count = re.subn(
                r"(?<![a-zA-Z0-9_./-])" + re.escape(name) + r"(?![a-zA-Z0-9_./-])",
                " ",
                rest,
            )
            if count and name not in inputs:
                inputs.append(name)
    if len(outputs) == 1:
        operations.add("写入")
    elif outputs:
        warnings.append("识别到多个输出文件，请保留一个目标")
    if len(inputs) > 6:
        warnings.append("输入文件超过六个，请缩小范围")
    if inputs:
        operations.add("读取")
    if NEGATIVE.search(goal):
        warnings.append("含否定表达，请手动核对步骤")
    return dict(
        goal=goal,
        operations=[n for n in LABELS if n in operations],
        files=inputs,
        output=outputs[0] if len(outputs) == 1 else "",
        warnings=warnings,
        receipts=[],
    )


def resume(store, scope):
    row = store.db.execute(
        """SELECT e.*,m.content FROM execution_runs e JOIN messages m ON m.id=e.goal_mid AND m.sid=e.sid AND m.role='user' WHERE e.scope=? AND e.mode='本地执行' AND NOT EXISTS(SELECT 1 FROM execution_links WHERE parent=e.scope) AND e.state NOT IN ('已完成','进行中')""",
        (scope,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "本次运行无法接续，请查看原会话")
    plan = Execution(row["content"])
    actions = store.rows(
        "SELECT * FROM execution_trace WHERE scope=? ORDER BY step", scope
    )
    completed = {a["tool"] for a in actions if a["state"] == "完成"}
    uncertain = {
        a["tool"]
        for a in actions
        if a["state"] in ("已批准", "中断待核", "未完成", "已取消")
        and a["tool"] not in READS
    }
    pending = plan.requested - completed - uncertain
    if pending - READS:
        pending |= plan.requested & READS
    warnings = []
    if uncertain:
        warnings.append("有写入或提醒的结果未核实，已从计划排除，请先核对实际状态。")
        pending &= READS
    if not pending:
        raise HTTPException(409, "没有可安全补做的操作，请核对原会话与回执")
    return dict(
        goal=plan.goal,
        scope=scope,
        operations=[k for k, v in LABELS.items() if v in pending],
        files=sorted(plan.files) if "read" in pending else [],
        output=plan.output if "write" in pending else "",
        warnings=warnings,
        receipts=[a["receipt"] for a in actions if a["receipt"]],
        sid=row["sid"],
    )


def validate_resume(store, scope, sid, text):
    proposal = resume(store, scope)
    try:
        plan = Execution(text)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if (
        not sid
        or sid != proposal["sid"]
        or not plan.requested <= {LABELS[label] for label in proposal["operations"]}
        or not plan.files <= set(proposal["files"])
        or (plan.output and plan.output != proposal["output"])
    ):
        raise HTTPException(409, "接续计划不能扩大原范围或重复已完成的操作")


def routes(app, store):
    @app.post("/api/executions/plan")
    async def preview(req: Request):
        if req.scope:
            return resume(store, req.scope)
        # 建议阶段仅解析用户显式给出的文件名，存在性与内容由执行时审批。
        inputs = OUTPUT.sub("", req.goal)
        names = set(QUOTED.findall(inputs))
        for clause in re.split(
            r"[，,。！；;\n]|(?:然后|并且|以及)", QUOTED.sub(" ", inputs)
        ):
            clause = re.sub(
                r"^(?:请|帮我|麻烦|先|再|并|读取|阅读|读|对比|比较|分析|查看|打开|把|将|从|\s)+",
                "",
                clause,
            )
            names.update(re.findall(r"[\w-][\w.-]{0,110}\.[a-zA-Z0-9]{1,8}", clause))
        return infer(req.goal, sorted(n for n in names if store.clean(n) == n))
