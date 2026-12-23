"""从用户本轮输入解析服务端目标。动态路径绑定到会话，不扩充全局项目列表。"""

import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, Field
from . import workspace


# 有空格、中文标点或紧邻中文说明的路径建议用引号或反引号包围。
QUOTED = re.compile(r"""["'`“「《](~?/(?!/)[^"'`”」》\n]+)["'`”」》]""")
BARE = re.compile(
    r"""(?<![a-zA-Z0-9_./:~@-])~?/(?!/)[^\s,，。、；;：:！!？?()（）<>"'`“”「」《》]+"""
)
COMMAND = re.compile(r"^/(?:项目|路径|文件|目录|读取)\s+")
INTENT = re.compile(
    "读|看|分析|检查|打开|项目|目录|文件|代码|整理|总结|梳理|解释|处理|修改|修复|排查|实现|测试|开发|review|inspect|read|analy[sz]e",
    re.I,
)


def parse(text):
    text = text.strip()
    explicit = COMMAND.match(text)
    body = COMMAND.sub("", text, count=1)
    if not explicit and re.match(
        r"^/(执行|研究|改进|写入|命令|回忆|记住|抓取|搜索|浏览|MCP)\s", body
    ):
        return None
    if not explicit and (
        (
            not INTENT.search(body)
            and not re.fullmatch(r"~?/(?:[^/\s]+/)+[^/\s]*", body)
            and not QUOTED.fullmatch(body)
        )
        or re.search(
            r"不要(?:读取|打开|访问)|不用(?:访问|读取)|别(?:读|打开)|```", body
        )
    ):
        return None
    body = re.sub(r"https?://[^\s，。]+", " ", body)
    matches = list(QUOTED.finditer(body))
    masked = list(body)
    for match in matches:
        masked[match.start() : match.end()] = " " * (match.end() - match.start())
    matches += list(BARE.finditer("".join(masked)))
    paths = set()
    for m in matches:
        if m.re == QUOTED:
            paths.add(m[1])
            continue
        # 中文分隔斜线不构成路径。紧邻中文时只接受明确动词后的多段路径。
        prefix = body[: m.start()]
        if prefix and re.search(r"[一-龥]$", prefix):
            if not re.search(
                r"(?:看|读|查看|检查|打开|分析|访问|进入|搜索|切换到|工作目录是)(?:一下|下)?$",
                prefix,
            ) or "/" not in m[0].lstrip("~/"):
                continue
        paths.add(m[0].rstrip("."))
    if not paths:
        return None
    if len(paths) != 1:
        raise ValueError("本轮请指定一个路径，多个文件可以指定共同项目目录")
    raw = paths.pop()
    if raw.startswith("/api/") and not explicit:
        return None
    return raw


@dataclass(frozen=True)
class Target:
    path: Path
    single: bool
    device: int
    inode: int

    @property
    def key(self):
        return hashlib.sha256(os.fsencode(self.path)).hexdigest()[:16]

    @property
    def root(self):
        return self.path.parent if self.single else self.path

    def check(self, data):
        if resolve(str(self.path), data) != self:
            raise ValueError("等待期间路径已变化，请重新发送")


def resolve(raw, data):
    if (
        os.getenv("LINGER_PI_PATHS", "1") == "0"
        or os.getenv("LINGER_PI_PROJECTS") == ""
    ):
        raise ValueError("服务已关闭对话路径访问")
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
    try:
        if path.resolve(strict=True) != path:
            raise ValueError("请提供真实路径，不支持符号链接")
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ValueError("路径不存在，请核对服务器路径。包含空格时请加引号") from exc
    except PermissionError as exc:
        raise ValueError("未授权，服务账号无法读取此路径，请选择有权限的目录") from exc
    except (OSError, RuntimeError) as exc:
        raise ValueError("路径解析失败，请指定可读的真实路径") from exc
    single = stat.S_ISREG(info.st_mode)
    if single:
        if (
            not workspace.allowed(Path(path.name))
            or info.st_nlink != 1
            or info.st_size > workspace.LIMIT
        ):
            raise ValueError("仅支持 512 KiB 以内的普通源码、文档和文本文件")
    elif not stat.S_ISDIR(info.st_mode):
        raise ValueError("目标不是普通文件或目录")
    if not single and path in (
        Path("/tmp"),
        Path("/home"),
        Path("/etc"),
        Path("/var"),
        Path("/usr"),
    ):
        raise ValueError("请指定具体的项目子目录")
    if not os.access(path, os.R_OK if single else os.R_OK | os.X_OK):
        raise ValueError("灵儿服务账号无权读取此路径")
    return Target(path, single, info.st_dev, info.st_ino)


class Query(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


def from_message(store, text):
    raw = parse(text)
    if raw is None:
        return None
    if store.clean(raw) != raw:
        raise ValueError("路径包含敏感信息")
    try:
        return resolve(raw, store.root)
    except ValueError:
        if Path(raw).expanduser().exists():
            raise
        # 无空格中文句子只在原路径不存在时尝试裁去常见语法后缀。
        trimmed = re.sub(
            r"(?:(?:下的|里面的|中的|的)(?:代码|项目|内容|文件|结构|日志|逻辑|源码|架构)|目录下|这个项目|这个目录|这个文件)$",
            "",
            raw,
        )
        if (
            trimmed == raw
            or not trimmed
            or QUOTED.search(text)
            or not Path(trimmed).name
        ):
            raise
        return resolve(trimmed, store.root)


def routes(app, store):
    @app.post("/api/projects/resolve")
    async def preview(req: Query):
        try:
            target = from_message(store, req.text)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if not target:
            return None
        return dict(key=target.key, path=str(target.path), single=target.single)
