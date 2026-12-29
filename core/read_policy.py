"""只读免确认范围来自本轮用户输入，不能由网页、历史记录或模型自行扩展。"""

import json
import re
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


def automatic(tool: str, args: dict, text: str) -> bool:
    if tool == "shell":
        return args["command"] in {"pwd", "date"}
    if tool not in {"search", "fetch", "browse"} or re.search(
        r"(?:不要|不用|请勿|禁止|别)(?:再|去)?(?:打开|访问|搜|联网|读取|抓取|浏览)",
        text,
    ):
        return False
    if tool == "search":
        query = args["query"].strip()
        # 绝不自动发送模型从私有上下文补入的检索词。
        return bool(
            query
            and query.casefold() in text.casefold()
            and not PRIVATE.search(query)
            and not re.search(r"://|(?:^|\s)[~/]|\[隐私\]|\[密钥\]", query)
        )
    if tool == "browse" and any(
        step["action"] != "extract" for step in json.loads(args["steps"])
    ):
        return False
    url = clean_link(args["url"])
    return bool(
        url
        and any(
            clean_link(link.rstrip(".,;!)]）")) == url for link in LINK.findall(text)
        )
    )
