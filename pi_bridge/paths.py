"""从用户本轮输入解析服务端目标。动态路径绑定到会话，不扩充全局项目列表。"""

import asyncio
import time
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, Field
from . import workspace, preview
from core import decision_events

LISTING_TTL = 1800


# 词法扫描只处理边界，不依赖动作词。带空格或混合文字的名字可用引号保留原文。
TOKEN = re.compile(
    r"""(?P<url>[a-zA-Z][\w+.-]*://[^\s，。！？]+)"""
    r"""|["'`“「《‘](?P<quoted>[^"'`”」》’\n]+)["'`”」》’]"""
    r"""|(?P<bare>[^\s,，。、；;：:！!？?()（）<>\[\]{}"'`“”「」《》‘’=]+)"""
)
# 这些是已有应用指令的语法边界，不参与自然语言的意图判断。
COMMAND = re.compile(r"^/(?:项目|路径|文件|目录|授权目录|读取|命令|MCP)\s+")
READ = r"读取|阅读|读一读|读一下|读下|读出|查看|打开|(?:^|请|帮我)读|\bread\b"
LIST = r"(?<![a-zA-Z])ls(?![a-zA-Z])(?:\s+-[a-zA-Z]+)*|列出|列举"
STAT = r"是否真的存在|是否存在|是不是存在|存不存在|存在|有无|有没有|是否有|在不在|在吗|能否找到|找得到|是否可读|是不是目录|是不是文件|能否读取"


@dataclass(frozen=True)
class PathCandidate:
    raw: str
    start: int
    end: int


def candidate(text, match):
    quoted = match.lastgroup == "quoted"
    start, end = match.span(match.lastgroup)
    raw = text[start:end]
    if not quoted:
        raw = raw.rstrip(".")
        # 句中紧邻中文的绝对路径，以斜杠为起点。英文单词之间的斜杠
        # 保留在同一词内，避免把缩写或日期的一部分当作绝对路径。
        slash = raw.find("/")
        if slash > 0 and raw[:slash].endswith(("~", ".")):
            prefix = raw[:slash].rstrip("~.")
            if prefix and not prefix[-1].isascii():
                start += len(prefix)
                raw = raw[len(prefix) :]
                slash = raw.find("/")
        if slash > 0 and not raw[slash - 1].isascii():
            if (
                slash + 1 == len(raw)
                or not raw[slash + 1].isascii()
                or raw[slash + 1 :].split("/")[0].isupper()
            ):
                return None
            start += slash
            raw = raw[slash:]
        # 文件扩展名之后的中文请求不是文件名。引号内的路径不做任何改写。
        raw = re.sub(
            r"(\.[a-zA-Z0-9]{1,12})(?:的内容|的正文|里面的内容|是否存在|存在吗)$",
            r"\1",
            raw,
        )
        if raw.startswith(("/", "~/", "./", "../")):
            raw = re.sub(
                r"/?(?:目录)?(?:下|下面|里|里面|中)(?:的文件|有哪些文件|有什么文件|的内容)$",
                "",
                raw,
            )
            if not raw:
                return None
            # ASCII 文件名后粘连的中文说明按文字边界切分；保留中文目录及扩展名。
            leaf = raw.rsplit("/", 1)[-1]
            if not leaf.isascii() and leaf[0].isascii():
                split = next(i for i, c in enumerate(leaf) if not c.isascii())
                if "." not in leaf[split:] and (
                    start > match.start()
                    or "." in leaf[:split]
                    or end == len(text)
                    or text[end : end + 1] in ("？", "?")
                ):
                    raw = raw[: len(raw) - len(leaf) + split]
    if not raw or raw.startswith("//"):
        return None
    parts = raw.removeprefix("~").strip("/").split("/")
    explicit = raw.startswith(("~/", "./", "../"))
    absolute = raw.startswith("/")
    suffix = Path(raw).suffix
    filename = bool(
        suffix
        and suffix[1:].isascii()
        and suffix[1:].isalnum()
        and not suffix[1:].isdecimal()
    )
    if not explicit and not filename:
        # 分隔数字和缩写按各段的 ASCII 部分判断，末尾可能直接粘连中文说明。
        segments = [part.encode("ascii", "ignore").decode() for part in parts]
        numeric = all(part.replace(".", "", 1).isdecimal() for part in segments)
        abbreviations = all(part.isupper() or part.isdecimal() for part in segments)
        if (numeric or abbreviations) and len(parts) > 1:
            return None
        if not absolute and "/" not in raw:
            # 无扩展名的单个普通词没有路径边界。带结构标记的独立标识可作工作区目标。
            if not (
                raw.isascii()
                and ("_" in raw or "-" in raw)
                and raw[0].isalpha()
                and any(c.isdigit() for c in raw)
            ):
                return None
        if not quoted and not raw.isascii() and not parts[0].isascii():
            return None
        # 句首并列主题后紧接整句说明，且各段均为无标记的普通词。
        if (
            not quoted
            and start == 0
            and not raw.startswith(("/home/", "/tmp/", "/srv/", "/mnt/", "/opt/"))
            and len(parts) >= 3
            and all(p.isalpha() for p in parts)
            and text[len(raw) :].startswith(("，", ",", "：", ":"))
        ):
            return None
    if "://" in raw or (not absolute and not explicit and "@" in raw):
        return None
    # 同一 URL 示例中的短路由片段没有文件、目录或相对路径标记。
    if (
        quoted
        and "://" in text[:start]
        and absolute
        and not filename
        and len(parts) == 2
        and all(p.isalpha() for p in parts)
    ):
        return None
    return PathCandidate(raw, start, start + len(raw))


def candidates(text):
    """提取所有目标，不探测文件系统，也不调用模型。"""
    command = COMMAND.match(text)
    for match in TOKEN.finditer(text, command.end() if command else 0):
        if match.lastgroup == "url":
            continue
        if match.lastgroup == "quoted":
            # 一对引号可以包住带空格的路径，也可以包住整条命令。
            # 非路径开头的代码片段重新分词，保留命令词供审批范围判定。
            start, end = match.span("quoted")
            fields = text[start:end].split()
            if (
                len(fields) > 1
                and text[start - 1] == "`"
                and fields[0].isascii()
                and fields[0].replace("-", "_").isidentifier()
                and any(
                    word.startswith(("/", "~/", "./", "../", "-"))
                    for word in fields[1:]
                )
            ):
                for inner in TOKEN.finditer(text, start, end):
                    if inner.lastgroup != "url" and (item := candidate(text, inner)):
                        yield item
                continue
        item = candidate(text, match)
        if item:
            yield item


def single(items):
    by_name = {item.raw: item for item in items}
    if len(by_name) > 1:
        raise ValueError("本轮请指定一个路径，多个文件可以指定共同项目目录")
    return next(iter(by_name.values()), None)


def parse(text):
    """项目预览仅接受明确的服务器目标，普通消息由 read_intent 先行收口。"""
    if re.search(r"不要(?:读取|打开|访问)|不用(?:访问|读取)|别(?:读|打开)|```", text):
        return None
    item = single(item for item in candidates(text) if item.raw.startswith(("/", "~/")))
    if not item:
        return None
    # 预览不把文中的无标记路由片段扩展为项目授权。
    if (
        not COMMAND.match(text)
        and item.raw != text
        and not Path(item.raw).suffix
        and not item.raw.startswith("~/")
        and item.raw.count("/") <= 2
        and all(p.isalpha() for p in item.raw.strip("/").split("/"))
    ):
        return None
    return item.raw


@dataclass(frozen=True)
class PendingTarget:
    """只绑定请求中的路径字符串，收到确认后才能核对类型与 inode。"""

    path: Path
    single: bool | None = None

    @property
    def root(self):
        return self.path

    @property
    def key(self):
        return hashlib.sha256(os.fsencode(self.path)).hexdigest()[:16]


@dataclass(frozen=True)
class Target:
    path: Path
    single: bool
    device: int
    inode: int

    @property
    def key(self):
        return PendingTarget(self.path).key

    @property
    def root(self):
        return self.path.parent if self.single else self.path

    def check(self, data, *, local_preview=False):
        if resolve(str(self.path), data, local_preview=local_preview) != self:
            raise ValueError("等待期间路径已变化，请重新发送")


def permitted_path(raw, data):
    if (
        os.getenv("LINGER_PI_PATHS", "1") == "0"
        or os.getenv("LINGER_PI_PROJECTS") == ""
    ):
        raise ValueError(
            "服务未授权对话路径访问，请核对 LINGER_PI_PATHS 与 LINGER_PI_PROJECTS"
        )
    if (
        not raw.startswith(("/", "~/"))
        or raw.startswith("//")
        or any(ord(c) < 32 for c in raw)
    ):
        raise ValueError("请提供服务器绝对路径或 ~/ 路径")
    path = Path(raw).expanduser()
    if (
        ".." in path.parts
        or path in (Path("/"), Path.home())
        or any(p.startswith(".") for p in path.parts)
    ):
        raise ValueError(
            "请指定具体工作目录或普通文本文件，不能使用根目录、主目录或隐藏路径"
        )
    if path.parts[1] in {"proc", "sys", "dev", "run", "boot"} or path.is_relative_to(
        data.resolve()
    ):
        raise ValueError("不允许访问系统运行目录或灵儿私有数据")
    if any(
        p.lower() in ("secrets", "credentials") or p.startswith("linger-project-")
        for p in path.parts
    ):
        raise ValueError("不允许访问凭据目录")
    return path


class Missing(ValueError):
    pass


def resolve(raw, data, *, local_preview=False):
    path = permitted_path(raw, data)
    try:
        if path.resolve(strict=True) != path:
            raise ValueError("请提供真实路径，不支持符号链接")
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise Missing("路径不存在，请核对服务器路径。包含空格时请加引号") from exc
    except PermissionError as exc:
        raise ValueError("未授权，服务账号无法读取此路径，请选择有权限的目录") from exc
    except (OSError, RuntimeError) as exc:
        raise ValueError("路径解析失败，请指定可读的真实路径") from exc
    single = stat.S_ISREG(info.st_mode)
    if single:
        if info.st_nlink != 1:
            raise ValueError("不支持硬链接")
        if local_preview:
            if not preview.supported(path):
                raise ValueError(
                    "文件存在，暂不支持预览此类型或文件名受限。支持普通文本、源码、DOCX、XLSX 和 PPTX"
                )
        elif not workspace.allowed(Path(path.name)) or info.st_size > workspace.LIMIT:
            raise ValueError(
                "路径存在，但不在允许读取范围，仅支持 512 KiB 以内的普通源码、文档和文本文件"
            )
    elif not stat.S_ISDIR(info.st_mode):
        raise ValueError("路径存在，但目标不是允许的普通文件或目录")
    if not single and path in (
        Path("/tmp"),
        Path("/home"),
        Path("/etc"),
        Path("/var"),
        Path("/usr"),
    ):
        raise ValueError("路径存在，但不在允许范围，请指定具体的项目子目录")
    if not os.access(path, os.R_OK if single else os.R_OK | os.X_OK):
        raise ValueError("灵儿服务账号无权读取此路径")
    return Target(path, single, info.st_dev, info.st_ino)


class Query(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


def from_message(store, text, *, defer=False):
    raw = parse(text)
    if raw is None:
        return None
    if store.clean(raw) != raw:
        raise ValueError("路径包含敏感信息")
    if defer:
        return PendingTarget(permitted_path(raw, store.root))
    return resolve(raw, store.root)


def routes(app, store):
    @app.post("/api/projects/resolve")
    async def preview(req: Query):
        try:
            target = from_message(store, req.text, defer=True)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if not target:
            return None
        return dict(key=target.key, path=str(target.path), single=target.single)


def operation(context):
    """先确定要展示的审批范围。批准后再按真实类型选择预览方式。"""
    if re.search(r"不要|请勿|无需|不用|别", context):
        return "stat"
    if re.search(r"(?:有哪些|有什么|有啥|列出|列一下).{0,4}(?:文件|目录)", context):
        return "ls"
    if re.search(STAT, context):
        return "stat"
    if re.search(LIST, context, re.I):
        return "ls"
    if re.search(READ, context, re.I):
        return "read"
    # 命令片段、仅核对目标以及网址混合场景不扩大为正文预览。
    if re.search(r"确认|检查|\bstat\b|://|`[^`]*[^`\s][^`]*`", context, re.I):
        return "stat"
    return "preview"


def read_intent(text):
    """先唯一确定目标，再决定审批范围。没有动作词也不能回退到模型。"""
    text = text.strip()
    explicit_read = re.fullmatch(r'/读取\s+[「“`"]([^」”`"\n]+)[」”`"]', text)
    if explicit_read:
        return "read", explicit_read[1]
    # “目录下的 文件名”是一个目标。先补全路径，再沿用单目标校验和审批。
    if not text.startswith(("/项目 ", "/改进 ")) and not re.search(r"https?://", text):
        text = re.sub(
            r"^(?P<verb>(?:请|帮我|麻烦你)?(?:读取|读一下|读下|读|查看|打开|列出|看看|看一下|列一下)?)(?:我(?:的)?|本机(?:的)?)?(?:下载目录|下载文件夹|Downloads(?:目录)?)(?=下|里|中|/|\s|[，。？]|$)",
            r"\g<verb> ~/Downloads",
            text,
        )
        # 引号内始终视为字面路径，避免重写含“下的”等字样的真实文件名。
        if not re.search(r'[「“`"《‘]', text):
            text = re.sub(
                r"((?:/|~/)[^\s，。！？]+?)/?\s*(?:目录)?(?:下面|下|里面|里|中)的\s*([^/\s，。！？]+\.[a-zA-Z0-9]{1,12})",
                r"\1/\2",
                text,
            )
        else:
            text = re.sub(
                r'((?:/|~/)[^\s，。！？「」“”`"]+?)/?\s*(?:目录)?(?:下面|下|里面|里|中)的\s*[「“`"]([^/「」“”`"\n]+)[」”`"]',
                r"「\1/\2」",
                text,
            )
        text = re.sub(
            r"^((?:请|帮我)?(?:读取|读下|读一下|打开|查看))(?=[^/\s「“`]+\.[a-zA-Z0-9]+)",
            r"\1 ",
            text,
        )
    items = list(candidates(text))
    from core import file_access

    if file_access.knowledge(text, items):
        return None
    item = single(items)
    if not item:
        return None
    context = list(text)
    for target in items:
        context[target.start : target.end] = " " * (target.end - target.start)
    return operation("".join(context)), item.raw


def scoped_path(store, sid, raw):
    """在既有授权范围内绑定相对目标，禁止隐式使用进程 cwd。"""
    if raw.startswith(("/", "~/")):
        return permitted_path(raw, store.root), None
    from core import session_root

    rel = session_root.relative(raw)
    if not rel.parts or any(part.startswith(".") for part in rel.parts):
        raise ValueError("相对路径不在允许范围，请指定授权目录内的普通文件")
    grant = session_root.pending_root(store, sid)
    if grant:
        target = grant[0]
        if target.single and rel != Path(target.path.name):
            raise ValueError("相对路径超出单文件授权范围，请重新授权目录")
        return permitted_path(str(target.root / rel), store.root), grant
    if session_root.scoped(store, sid) or len(rel.parts) != 1:
        raise ValueError("相对路径缺少有效的目录授权，请先用 /目录 授权或提供绝对路径")
    ctx = store.file_context.get(sid)
    if ctx:
        same = [p for p in ctx.results if p.name == raw]
        if len(same) > 1:
            raise ValueError("存在同名文件，请按编号或完整路径读取")
        if same:
            if ctx.until <= time.monotonic():
                raise ValueError("目录列表已过期，请重新列目录或提供完整路径")
            return permitted_path(str(same[0]), store.root), None
    return store.workspace / rel, None


@decision_events.tracked
async def check_once(run, request):
    from core.session_root import scoped as session_scoped

    op, raw = request
    run.tool_name = "path_" + op
    run.provider = run.kind = "offline"
    if run.store.clean(raw) != raw:
        raise ValueError("路径包含敏感信息")
    sid = run.root_sid or run.sid
    path, grant = scoped_path(run.store, sid, raw)
    local = path.parent == run.store.workspace
    from core import local_files, file_access

    await file_access.confirm(run, [path], file_access.READS[op])
    ctx = run.store.file_context.get(sid)
    if ctx and path in ctx.results:
        ctx.root.check(run.store.root, local_preview=True)
    auto = not local and local_files.trusted_grant(run.store, path)
    if local:
        from tools import file_path

        if run.store.workspace.is_symlink():
            raise ValueError("路径不在工作区允许范围内")
        path = file_path(run.store, path.name)
        try:
            info = path.stat()
        except FileNotFoundError:
            return f"已检查，路径不存在：{raw}"
        except PermissionError:
            raise ValueError("无权访问工作区路径") from None
        result = f"路径存在（文件）：{raw}"
        if op in ("read", "preview"):
            run.completed.append("路径存在（文件）")
            if not workspace.allowed(Path(path.name)):
                raise ValueError("路径存在，但不在工作区允许读取范围内")
            if info.st_size > workspace.LIMIT:
                raise ValueError("路径存在，文件大小超出允许读取范围")
            body = await run.tool("read", {"name": path.name})
            return result + "\n" + (body or "（空文件）")
        return result
    if grant:
        from core import session_root

        if session_root.grant(run.store, sid) is not grant:
            raise ValueError("相对路径授权已变化或过期，请重新授权目录")
    try:
        target = resolve(str(path), run.store.root, local_preview=True)
    except Missing:
        return f"已检查，路径不存在：{path}"
    result = f'路径存在（{"文件" if target.single else "目录"}）：{path}'
    run.completed.append(result.split("：", 1)[0])
    if op in ("read", "preview"):
        op = "read" if target.single else "ls"
    if op == "read" and target.single:
        content = await asyncio.to_thread(preview.read, target)
        target.check(run.store.root, local_preview=True)
        if grant and session_root.grant(run.store, sid) is not grant:
            raise ValueError("目录授权已变化，已停止预览")
        if auto and auto != local_files.trusted_grant(run.store, path):
            raise ValueError("目录授权已变化，已停止预览")
        if path.parent != Path.home():
            try:
                root = resolve(str(path.parent), run.store.root)
            except ValueError:
                pass
            else:
                ctx = run.store.file_context.get(sid)
                if ctx and ctx.until > time.monotonic() and path in ctx.results:
                    ctx.selected = [path]
                else:
                    local_files.remember(run.store, sid, root, [path], [path])
        return result + "\n" + (run.store.clean(content) or "（未提取到文本）")
    if op == "ls" and not target.single:
        from itertools import islice

        names = []
        skipped = 0
        for child in islice(path.iterdir(), 501):
            if len(names) + skipped >= 500:
                skipped += 1
                break
            if (
                child.is_symlink()
                or child.name.startswith(".")
                or child.name.lower() in workspace.SKIP
                or child == run.store.root
                or not child.name.isprintable()
                or run.store.clean(child.name) != child.name
            ):
                skipped += 1
                continue
            if child.is_dir() or (
                child.is_file()
                and preview.supported(child)
                and child.stat().st_nlink == 1
            ):
                names.append(child.name)
            else:
                skipped += 1
        target.check(run.store.root)
        shown = []
        size = 0
        for name in sorted(names):
            if size + len(name) + 1 > 5000:
                break
            shown.append(name)
            size += len(name) + 1
        local_files.remember(run.store, sid, target, [path / n for n in shown])
        local_files.send_choices(run, [path / n for n in shown])
        listing = (
            "\n".join(f"{i}. {n}" for i, n in enumerate(shown, 1))
            or "没有可预览的文件或子目录"
        )
        if skipped or len(shown) < len(names):
            listing += "\n（部分条目因类型、权限或展示上限未列出）"
        hint = (
            "编号保留 30 分钟，读取或进入目录时需再次确认。也可以发送 /读取 「文件名」。"
            if not grant
            and not run.store.session_roots.get(sid)
            and not session_scoped(run.store, sid)
            else "请发送 /读取 「完整文件路径」继续预览。"
        )
        return result + "\n" + listing + "\n" + hint
    return result
