"""只读免确认范围来自本轮用户输入，不能由网页、历史记录或模型自行扩展。"""

import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit, unquote

LINK = re.compile(r"""https://[^\s<>"'`「」“”，。！？；、]+""", re.I)
PRIVATE = re.compile(
    r"密码|密钥|私钥|身份证|手机号|验证码|银行卡|凭据|住址|病历|[\w.+-]+@[\w.-]+|\d{11,}|(?:api[_-]?key|password|signature|token|session|secret|auth|code|ticket|sig)=",
    re.I,
)
ACTION = re.compile(
    r"(?:^|/)(?:delete|remove|unsubscribe|logout|signout|confirm|activate|reset|approve|pay|revoke)(?:$|[/?])|[?&](?:action|do|cmd)=",
    re.I,
)


def clean_link(url: str) -> str:
    try:
        u = urlsplit(url)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.username is not None
            or u.port not in (None, 443)
            or "\\" in url
        ):
            return ""
        value = unquote(url)
        if PRIVATE.search(unquote(u.query)) or ACTION.search(value):
            return ""
        return u._replace(path=u.path or "/", fragment="").geturl()
    except ValueError:
        return ""


WEB_TOOLS = {"search", "fetch", "browse"}


@dataclass(frozen=True)
class ReadDecision:
    reason_code: str
    reason: str
    automatic: bool = False
    blocked: bool = False


def decide(
    tool: str,
    args: dict,
    text: str,
    enabled: bool | None = True,
    *,
    allowed: bool = True
) -> ReadDecision:
    """判断已校验的参数。上层限制优先，浏览器偏好只能缩小免确认范围。"""
    if not allowed or (
        tool in WEB_TOOLS
        and re.search(
            r"(?:不要|不用|请勿|禁止|别)(?:再|去)?(?:打开|访问|搜|联网|读取|抓取|浏览)",
            text,
        )
    ):
        return ReadDecision(
            "network_forbidden", "本轮禁止此操作，已拦截本次网页请求。", blocked=True
        )
    if tool not in WEB_TOOLS and tool != "shell":
        return ReadDecision("other_tool", "按工具自身的授权规则处理。")
    if enabled is None:
        return ReadDecision(
            "preference_unknown", "发起请求时，当前客户端未报告免确认偏好，需要先确认。"
        )
    if not enabled:
        return ReadDecision(
            "preference_off", "发起请求时，公开网页与查询免确认未开启。"
        )
    if tool == "shell":
        if args["command"] in {"pwd", "date"}:
            return ReadDecision("local_read", "只读本地命令。", automatic=True)
        return ReadDecision("other_tool", "按命令自身的授权规则处理。")
    if tool == "search":
        query = args["query"].strip()
        if PRIVATE.search(query) or re.search(
            r"://|(?:^|\s)[~/]|\[隐私\]|\[密钥\]", query
        ):
            return ReadDecision(
                "sensitive_query", "搜索词含敏感标记、网址或路径，需要先核对。"
            )
        if not query or query.casefold() not in text.casefold():
            return ReadDecision(
                "query_not_in_turn",
                "搜索词不是本轮原文中的连续片段。补入上文或模型生成的词，需要先确认再交给搜索引擎。",
            )
        return ReadDecision(
            "explicit_query", "本轮原文中的非敏感搜索词可免确认。", automatic=True
        )
    if tool == "browse" and any(
        step["action"] != "extract" for step in json.loads(args["steps"])
    ):
        return ReadDecision(
            "interactive_browse", "本次浏览包含提取文字以外的操作，需要单独确认。"
        )
    url = clean_link(args["url"])
    if not url:
        return ReadDecision(
            "unsafe_link",
            "链接含敏感参数、操作路径或不符合公开 HTTPS 地址要求，需要先核对。",
        )
    if not any(
        clean_link(link.rstrip(".,;!)]）")) == url for link in LINK.findall(text)
    ):
        return ReadDecision(
            "link_mismatch",
            "链接与本轮原文不匹配。搜索结果中的新链接和改写地址仍需核对。",
        )
    return ReadDecision(
        "explicit_link", "本轮明确提供的公开 HTTPS 原链接可免确认。", automatic=True
    )


def automatic(tool: str, args: dict, text: str) -> bool:
    return decide(tool, args, text).automatic


def approval_reason(tool: str, args: dict, text: str, enabled: bool) -> str:
    return decide(tool, args, text, enabled).reason


def settings_help(store, sid: int, text: str, enabled: bool) -> str:
    """保留旧调用接口，使用同一份目录和帮助说明。"""
    from core import affordances as a, help_intent, self_help

    prior, mid = self_help.previous(store, sid)
    kind = help_intent.classify(
        text, prior, bool(mid and self_help.recent(store, sid, mid))
    )
    if kind not in (a.NETWORK, a.PROJECT):
        return ""
    req = self_help.Inspect(help_id=kind, sid=sid, quick_reads=enabled)
    return self_help.inspect(store, req, text, measure=False)["summary"]
