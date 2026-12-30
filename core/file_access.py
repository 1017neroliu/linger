"""本机只读能力与一次性审批。解析目标不代表已获得读取权限。"""

import os
import re
from pathlib import Path

from core import session_root, decision_events

SCOPE = "仅限本次请求列出的目标和操作，60 秒内确认，执行后失效，不跨请求复用。"
BOUNDARY = "不能越过当前授权根访问上级目录。请明确指定允许访问的绝对路径，另行确认。"
READS = {
    "stat": "检查存在性及类型",
    "ls": "列出当前层的可用名称",
    "read": "读取文本或 Office 正文前 5000 字，若是目录则仅列出当前层可用名称",
    "preview": "预览文件前 5000 字或列出目录当前层的可用名称",
    "tree": "查看最多 7 层目录结构",
    "find": "按名称或修改日期查找文件",
    "grep": "在最多 100 个文件的前 5000 字中搜索正文",
    "list": "列出当前层的可用名称",
}


def description():
    enabled = (
        os.getenv("LINGER_PI_PATHS", "1") != "0"
        and os.getenv("LINGER_PI_PROJECTS") != ""
    )
    source = (
        "允许范围内的本机路径"
        if enabled
        else "普通工作区（服务器路径访问已由部署设置关闭）"
    )
    return (
        f"可以在{source}检查存在性、列出目录、预览文件。"
        "实际读取前会弹出只读确认卡。"
        + SCOPE
        + BOUNDARY
        + "不提供任意终端访问。普通工作区命令限 ls、pwd、date，授权目录另支持受限 find、grep。"
        "隐藏路径、系统受限目录和应用私有数据不开放。写入和分享给模型需另行核对。"
    )


def public_type(raw):
    from pi_bridge.workspace import SUFFIXES

    suffix = Path(raw).suffix.lower().lstrip(".")
    return f".{suffix} 文件" if suffix in SUFFIXES else "路径"


def parent_request(text):
    return bool(
        re.search(
            r"(?:上(?:一|两|几)?级|上(?:一)?层|父)(?:目录|文件夹)|\bparent directory\b",
            text,
            re.I,
        )
    )


def question(text):
    """区分询问助手能力与带具体目标的执行请求。"""
    if text.startswith("/") or re.search(
        "(?:当前|这个|下载|指定|刚才的)(?:目录|文件夹).*(?:哪些|有什么|有啥|多少)", text
    ):
        return False
    subject = re.search(
        r"(?:能否|可不可以|支持|具备|有无|有没有|可以|能|有哪些|权限|能力|可用|会不会|无法|不行)",
        text,
    )
    domain = re.search(
        r"文件系统|文件夹|目录|终端|路径|命令行|[Ss]hell|(?:读写|读取|写入|修改|列|访问|查看|操作)文件|文件权限|\bls\b",
        text,
    )
    return bool(
        domain
        and subject
        and not re.search(r"帮我|给我|请你|执行一下|列出来|试一下", text)
        and (
            re.search(
                r"[?？]|吗|么|能否|能不能|可不可以|是否|有没有|有无|权限|支持哪些|能力|会不会|可用",
                text,
            )
            or re.search(r"你(?:现在|目前)?(?:能|可以|支持)", text)
        )
    )


def knowledge(text, items):
    """在目标之外判断提问指向通用语义还是本机事实。不明确时保留读取审批。"""
    if not items or text.split()[0] in {
        "/读取",
        "/命令",
        "/分析",
        "/目录树",
        "/文件列表",
        "/批量读取",
        "/找文件",
        "/搜内容",
    }:
        return False
    context = list(text)
    for item in items:
        context[item.start : item.end] = " " * (item.end - item.start)
    query = "".join(context).strip()
    if not query:
        return False
    generic = re.search(
        r"一般|通常|惯例|按约定|按标准|普遍|典型|常见|默认|理论上|概念|科普|\b(?:typically|usually|conventionally|generally)\b",
        query,
        re.I,
    )
    definition = re.search(
        r"用途|作用|含义|意义|定义|由来|区别|功能|原理|代表什么|干什么用|做什么用|用来|是干嘛|有什么用|是做什么|是干什么|是什么(?:目录|路径|文件夹|意思)|(?:怎么|如何)(?:使用|组织|理解)|为什么(?:要|会有)|\b(?:purpose|meaning|explain|used for)\b",
        query,
        re.I,
    )
    # 否定只约束同一个动作，后一分句的实际操作要求优先。
    rest, negated = re.subn(
        r"(?:不要|不用|无需|不必|请勿|别)(?:实际|真的|去|在本机)?(?:访问|读取|检查|打开|探测|操作|查找|看)(?:本机)?",
        "", query,
    )
    local_fact = re.search(
        r"本机|这台|我的电脑|当前|现在|实际|是否存在|在不在|有没有|能否访问|有无|多少个|列出|列一下|读取|读出|打开|检查|查一下|帮我看|看一眼|实测|探测|检索|扫描|\b(?:ls|stat|cat|grep|find|exists?)\b",
        rest,
        re.I,
    )
    inquiry = re.search(
        r"什么|为何|为什么|怎么|如何|哪些|哪里|干嘛|解释|介绍|说明|讲讲|[?？]|\b(?:what|why|how)\b",
        query,
        re.I,
    )
    return bool(
        not local_fact and (definition or (generic or negated) and inquiry)
    )


async def confirm(run, targets, scope, *, defer=False):
    from agent import Declined

    target = "\n".join(map(str, targets))
    if not target or run.store.clean(target) != target:
        raise ValueError("目标无效或含敏感信息")
    try:
        await session_root.approve(
            run,
            "path_check",
            {
                "目标": target,
                "权限": scope + "。" + SCOPE,
            },
        )
    except Declined:
        run.store.audit(run.sid, "本次只读检查", "拒绝或超时，未读取")
        raise
    run.store.audit(run.sid, "本次只读检查", "已批准 · 仅本次")
    run.completed.append("已获本次只读授权")
    if defer:
        return decision_events.approved("path_check")
    return decision_events.start("path_check")
