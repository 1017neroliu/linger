import asyncio
import http.client
import ipaddress
import re
import socket
import subprocess
from urllib.parse import urlencode, urlsplit

from bs4 import BeautifulSoup

from storage import atomic, now

SPECS = {
    "artifact": (
        "用户明确要求生成可导出产物时调用。format 为 md 文档、page 纯文本网页、check 每行一项的勾选清单。body 只写正文，不写代码。",
        ["title", "format", "body"],
    ),
    "watch": (
        "用户明确要求定期查看指定公开网页变化时使用。title 是主题，url 是用户提供的 HTTPS 地址，when 为五段 cron。缺地址或时间先询问。",
        ["title", "url", "when"],
    ),
    "schedule": (
        "用户明确要求时创建定时提醒或后台分析。kind 为 reminder 或 agent，when 为带时区的 ISO 时间、五段 cron、或 now（立即）。text 为任务全文。",
        ["kind", "when", "text"],
    ),
    "browse": (
        "公开静态网页，steps 是 JSON 数组字符串，每项 action=fill/click/extract，selector 为 CSS，fill 含 value。只允许同站 GET，extract 前三项。",
        ["url", "steps"],
    ),
    "mcp": (
        "调用已注册 MCP，arguments 为 JSON 对象字符串",
        ["endpoint", "name", "arguments"],
    ),
    "recall": ("按用户实际问题检索原始档案、长期记忆和旧对话，只引用相关陈述。无命中不代表从未提供", ["query"]),
    "time": ("查询当前时间", []),
    "read": ("读取工作区单个文本文件", ["name"]),
    "write": (
        "创建或修改工作区文本文件。修改仅支持整份覆盖，content 必须是完整新正文",
        ["name", "content"],
    ),
    "remember": (
        "追加记忆。用户档案和偏好选 USER.md，长期决定选 MEMORY.md，当天事件选 daily",
        ["name", "content"],
    ),
    "shell": ("只接受完整命令 pwd、ls、date", ["command"]),
    "search": ("Bing 网页搜索", ["query"]),
    "fetch": ("读取公网 HTTPS 网页", ["url"]),
}
SCHEMA = [
    dict(
        type="function",
        function=dict(
            name=k,
            description=d,
            parameters=dict(
                type="object",
                properties={
                    p: {"type": "string", "enum": ["USER.md", "MEMORY.md", "daily"]}
                    if k == "remember" and p == "name"
                    else {"type": "string"}
                    for p in fields
                },
                required=fields,
                additionalProperties=False,
            ),
        ),
    )
    for k, (d, fields) in SPECS.items()
]


def memory_name(content, name=""):
    if re.match(r"日记[：:]", content) or name.lower() in (
        "daily",
        "daily.md",
        "today",
        "日记",
    ):
        return now()[:10] + ".md"
    if re.search(r"决定|决策|约定|定下", content):
        return "MEMORY.md"
    if re.search(
        r"偏好|我喜欢|我更喜欢|我不喜欢|我习惯|称呼我|叫我|我偏爱|我希望以后|以后(?:请|回复|回答)|今后(?:请|回复|回答)",
        content,
    ):
        return "USER.md"
    from memory.personal import concepts, KIN
    if concepts(content) & (KIN | {"家庭", "姓名", "目标", "职业"}):
        return "USER.md"
    if name.lower() in ("user", "user.md", "profile", "偏好"):
        return "USER.md"
    return "MEMORY.md"


class MemoryVerificationError(ValueError):
    """写入已提交，无法确认文件当前内容。"""


class BingRedirect(ValueError):
    """仅供隔离浏览器重新导航到经过核对的区域站点。"""

    def __init__(self, url):
        super().__init__("Bing 跳转到中文站")
        self.url = url


class SearchResults(str):
    """保留搜索结果真实链接，避免把标题里的网址当作来源。"""

    def __new__(cls, rows):
        value = super().__new__(cls, "\n".join(f"{title} {link}" for title, link in rows))
        value.links = tuple(link for _, link in rows)
        return value


def webpage(url, search=False, raw=False, *, image=False):
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or u.port not in (None, 443)
        or not u.hostname
        or u.username is not None
    ):
        raise ValueError("仅允许公网 HTTPS 地址")
    host = u.hostname.encode("idna").decode()
    if not re.fullmatch("[a-zA-Z0-9.-]+", host):
        raise ValueError("域名无效")
    ips = [r[4][0] for r in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
    for ip in ips:
        addr = ipaddress.ip_address(ip)
        if (
            not addr.is_global
            or addr.is_multicast
            or getattr(addr, "ipv4_mapped", None)
        ):
            raise ValueError("禁止访问非公网地址")
    # 固定已校验的地址，TLS 仍校验证书域名。禁止跟随重定向。
    conn = http.client.HTTPSConnection(host, timeout=7)
    conn._create_connection = lambda *a, **kw: socket.create_connection(
        (ips[0], 443), 7
    )
    try:
        from urllib.parse import quote

        conn.request(
            "GET",
            quote(
                (u.path or "/") + ("?" + u.query if u.query else ""), safe="/%?=&:+,;@"
            ),
            headers={"User-Agent": "Mozilla/5.0 Linger/1.0"},
        )
        response = conn.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            target = response.getheader("Location", "")
            expected = u._replace(netloc="cn.bing.com", fragment="").geturl()
            if (
                raw
                and host == "www.bing.com"
                and u.path in ("/", "/search")
                and target == expected
            ):
                raise BingRedirect(expected)
            raise ValueError(
                f"HTTP {response.status}，已阻止页面重定向，请直接使用目标页面的 HTTPS 地址"
            )
        if image:
            mime = response.getheader("Content-Type", "").split(";")[0].lower()
            if response.status != 200 or mime not in ("image/jpeg", "image/png", "image/webp"):
                raise ValueError("没有可用的文章配图")
            limit = 3 * 1024 * 1024
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError("文章配图过大")
            return data
        if response.status != 200 or not response.getheader(
            "Content-Type", ""
        ).startswith("text/"):
            raise ValueError(f"网页不可用 HTTP {response.status}")
        doc = BeautifulSoup(response.read(512000), "html.parser")
        if raw:
            for elem in doc.select("script,iframe,object,embed,meta[http-equiv],base"):
                elem.decompose()
            return str(doc)
        if search:
            hits = []
            for a in doc.select("li.b_algo h2 a[href]")[:5]:
                link = a["href"]
                hits.append((a.get_text(strip=True), link))
            if not hits:
                raise ValueError("未取得搜索结果，可能受到访问限制")
            return SearchResults(hits)
        return doc.get_text(" ", strip=True)[:5000]
    except TimeoutError as exc:
        raise ValueError("网页连接或读取超时，请稍后重试") from exc
    except socket.gaierror as exc:
        raise ValueError("网页域名解析失败，请检查网址和网络") from exc
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        raise ValueError("网页连接失败") from exc
    finally:
        conn.close()


def file_path(store, name):
    if not re.fullmatch(r"[\w-][\w .-]{0,119}", name):
        raise ValueError("仅允许工作区根目录的普通文件名")
    path = store.workspace / name
    if path.is_symlink() or (
        path.exists() and (not path.is_file() or path.stat().st_nlink != 1)
    ):
        raise ValueError("禁止访问链接或特殊文件")
    return path


def validate(store, tool, args):
    if (
        tool not in SPECS
        or not isinstance(args, dict)
        or set(args) != set(SPECS[tool][1])
    ):
        raise ValueError("不支持的工具或参数")
    if any(
        not isinstance(v, str) or len(v) > 12000 or store.clean(v) != v
        for v in args.values()
    ):
        raise ValueError("参数过长或含敏感信息")
    if tool == "artifact" and (
        args["format"] not in ("md", "page", "check")
        or not 0 < len(args["title"].strip()) <= 140
        or not args["body"].strip()
    ):
        raise ValueError("产物标题、格式或正文不正确")
    if tool == "browse":
        from browsing import plan

        plan(**args)
    if tool == "mcp":
        from connectors import validate_call

        validate_call(store, **args)
    if tool == "shell" and args["command"] not in ("pwd", "ls", "date"):
        raise ValueError("已拦截命令，仅允许 pwd、ls、date")
    if tool in ("write", "read"):
        file_path(store, args["name"])
    if tool == "remember":
        if not args["content"].strip():
            raise ValueError("记忆不能为空，请输入要保存的内容")
        if not re.fullmatch(r"[\w.-]*", args["name"]) or ".." in args["name"]:
            raise ValueError("请使用 USER.md、MEMORY.md 或 daily，不能指定路径")
        if (
            re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", args["name"])
            and args["name"] != now()[:10] + ".md"
        ):
            raise ValueError("日记日期已变化，请选择今天的日记")
        if args["name"] != now()[:10] + ".md":
            args["name"] = memory_name(args["content"], args["name"])
        if args["name"] not in store.notes():
            raise ValueError("请检查记忆文件日期后重试")


async def execute(store, tool, args, report=None):
    validate(store, tool, args)
    if tool == "browse":
        from browsing import browse

        return await browse(**args, report=report)
    if tool == "mcp":
        from connectors import call

        return await call(store, **args)
    if tool == "recall":
        from recall import ranked_search, health
        from memory import summaries
        from memory.index import drain

        from memory import personal

        scoped = personal.personal_search(args["query"])
        if not scoped:
            await drain(store)
        hits = await ranked_search(store, args["query"])
        extra = [] if scoped else summaries.search(store, args["query"])
        return (
            "\n".join(
                f"[{hit['source']}] {hit['text'][:550]}" for hit in (extra + hits)[:8]
            )
            or "无匹配结果。" + health(store)["empty"]
        )
    if tool == "time":
        return now()
    if tool == "shell":
        result = await asyncio.to_thread(
            subprocess.run,
            ["/usr/bin/" + args["command"]],
            cwd=store.workspace,
            env={"LANG": "C.UTF-8"},
            capture_output=True,
            timeout=3,
            check=True,
        )
        return result.stdout[:5000].decode(errors="replace") or "命令完成，无输出"
    if tool == "search":
        return await asyncio.to_thread(
            webpage,
            "https://cn.bing.com/search?" + urlencode({"q": args["query"]}),
            True,
        )
    if tool == "fetch":
        return await asyncio.to_thread(webpage, args["url"])
    name = args["name"]
    if tool == "remember":
        before = store.notes()[name]
        from memory import index
        import sqlite3

        path = store.memory / name
        if path.read_text(encoding="utf8") != before:
            raise ValueError("原文件存在脱敏内容，已停止写入")
        content = args["content"].strip()
        from memory.personal import visible_notes

        if content in before.splitlines():
            if content not in visible_notes(store, {name: before})[name].splitlines():
                raise ValueError("相同记录已排除或过期，未重新启用")
            return "已核实原记录，无需重复追加到 " + name
        text = (
            before
            + ("\n" if before and not before.endswith("\n") else "")
            + args["content"].strip()
            + "\n"
        )
        if len(text) > 12000:
            raise ValueError("记忆已满，请先整理")
        atomic(path, text)
        try:
            if path.read_text(encoding="utf8") != text:
                raise OSError("readback mismatch")
        except (OSError, UnicodeError) as exc:
            raise MemoryVerificationError(
                "已尝试写入但回读核验失败，保存状态未确认，请核对记忆手册。"
            ) from exc
        try:
            index.files(store)
            if not store.db.execute(
                "SELECT 1 FROM recall_files WHERE name=? AND stamp=?",
                (name, index.version(path)),
            ).fetchone():
                raise ValueError("索引版本未同步")
        except (sqlite3.Error, OSError, ValueError):
            store.index_warning = "原文已保存，索引更新失败，等待重试"
            return "已追加到 " + name + "，回读成功，索引待更新"
        return "已追加到 " + name
    path = file_path(store, name)
    if tool == "read":
        with path.open(encoding="utf8") as f:
            return f.read(5000)
    atomic(path, args["content"])
    return "已写入 " + name
