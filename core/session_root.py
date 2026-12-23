"""同一会话的只读根授权。能力只活在当前进程，目录变化即失效。"""

import asyncio
import fnmatch
from pathlib import Path
import re
import secrets
import shlex
import tempfile
import time
from datetime import datetime

TTL = 1800


def bind(store, sid, target, model=None):
    target.check(store.root)
    store.session_roots[sid] = (target, model, time.monotonic() + TTL)


def grant(store, sid):
    row = store.session_roots.get(sid)
    if not row or row[2] <= time.monotonic():
        store.session_roots.pop(sid, None)
        return None
    row[0].check(store.root)
    return row


def relative(name):
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or name.startswith("~"):
        raise ValueError("超出授权根目录。请用 /目录 加目标目录绝对路径重新授权")
    return path


def readonly(root, files, command):
    argv = shlex.split(command)
    if not argv:
        raise ValueError("命令为空，请输入 ls、find、grep、date 或 pwd")
    name, *args = argv
    if name == "pwd" and not args:
        return str(root)
    if name == "date" and not args:
        return datetime.now().astimezone().isoformat(timespec="seconds")
    if any(".." in Path(a).parts or a.startswith(("/", "~")) for a in args):
        raise ValueError("超出授权根目录。请用 /目录 加目标目录绝对路径重新授权")
    if name == "ls" and len(args) <= 1:
        base = relative(args[0] if args else ".")
        if base in files:
            return str(base)
        rows = sorted(
            {p.relative_to(base).parts[0] for p in files if p.is_relative_to(base)}
        )
        if not rows and base != Path("."):
            raise ValueError("路径不存在或已被过滤，请核对目录")
    elif name == "find" and (
        args in ([], ["."]) or len(args) == 3 and args[:2] == [".", "-name"]
    ):
        rows = [
            str(p) for p in files if len(args) < 3 or fnmatch.fnmatch(p.name, args[2])
        ]
    elif name == "grep" and args:
        if args[0] in ("-n", "-r", "-rn", "-R", "-Rn"):
            args = args[1:]
        if not 1 <= len(args) <= 2 or not args[0]:
            raise ValueError("用法：grep 关键词 [相对路径]")
        base = relative(args[1] if len(args) == 2 else ".")
        rows = []
        for p, body in files.items():
            if p.is_relative_to(base):
                for n, line in enumerate(body.splitlines(), 1):
                    if args[0] in line:
                        rows.append(f"{p}:{n}:{line[:240]}")
                        if len(rows) >= 100:
                            break
            if len(rows) >= 100:
                break
    else:
        raise ValueError(
            "命令或参数不在白名单。可用 ls、find . -name、grep 关键词、pwd、date"
        )
    return "\n".join(rows)[:5000] or "没有匹配的可读文件"


async def approve(run, tool, detail):
    from agent import Declined, APPROVAL_TIMEOUT

    token = secrets.token_urlsafe()
    future = asyncio.get_running_loop().create_future()
    run.pending[token] = future
    run.send("state", "等待确认")
    run.send("approval", dict(token=token, tool=tool, args=detail))
    try:
        if not await asyncio.wait_for(future, APPROVAL_TIMEOUT):
            raise Declined("已拒绝，未执行")
    except asyncio.TimeoutError:
        raise Declined("授权超时，未执行") from None
    finally:
        run.pending.pop(token, None)
        run.send("close", None)


async def local(run, text):
    from pi_bridge import paths, workspace
    from core import conversation

    s = run.store
    sid = getattr(run, "root_sid", None) or run.sid
    if re.fullmatch(r"/(?:目录|授权目录)\s+.+", text):
        target = paths.from_message(s, re.sub("^/授权目录", "/目录", text))
        if not target or target.single:
            raise ValueError("请使用 /目录 加具体目录绝对路径")
        await approve(
            run,
            "root",
            {
                "本机目录": str(target.path),
                "授权范围": "当前会话 30 分钟，允许只读检索。新建文件另行确认。向 Pi 发送需另行确认。",
            },
        )
        branch = conversation.branch(s.db, sid, target.key, target)
        bind(s, sid, target)
        conversation.activate(s.db, sid, branch["sid"])
        s.audit(sid, "授权工作目录", "本机只读 · 30 分钟")
        return f"当前工作目录为 {target.path}。可用 /命令 ls、/命令 grep 关键词、/读取 文件名。"
    if re.fullmatch(r"(?:ls|pwd|date|find|grep)(?:\s+.*)?", text) and (
        getattr(run, "root_sid", None) or sid in s.session_roots
    ):
        text = "/命令 " + text
    if not re.match(r"^/(命令|读取|写入)\s+", text):
        return None
    row = grant(s, sid)
    if not row:
        previous = conversation.current(s.db, sid)
        if previous and previous["path"]:
            raise ValueError("目录未授权或授权已过期，请用 /目录 加绝对路径重新授权")
        return None
    target = row[0]
    op, argument = text.split(maxsplit=1)
    root = target.root
    if op == "/命令":
        with tempfile.TemporaryDirectory(prefix="linger-project-") as tmp:
            files = await asyncio.to_thread(
                workspace.snapshot,
                root,
                Path(tmp),
                s.root,
                target.path.name if target.single else None,
            )
        if grant(s, sid) != row:
            raise ValueError("授权目录已变化，请重新授权")
        result = readonly(target.path, files, argument)
    else:
        name, _, body = argument.partition(" ") if op == "/写入" else (argument, "", "")
        rel = relative(name)
        if target.single and rel != Path(target.path.name):
            raise ValueError("超出单文件授权，请先授权其所在目录")
        old = workspace.current(root, rel, s.root)
        if op == "/读取":
            if old is None:
                raise ValueError("路径不存在，请检查相对路径")
            result = old[:5000]
        else:
            if old is not None:
                raise ValueError("禁止直接覆盖项目文件，请通过项目修改任务核对差异")
            if not body.strip() or len(body) > 12000:
                raise ValueError("请填写不超过 12000 字的文件内容")
            await approve(run, "pi_edit", {"文件": str(root / rel), "变更": body})
            if grant(s, sid) != row:
                raise ValueError("授权已变化，请重新指定目录")
            workspace.apply(root, rel, s.root, None, body)
            result = "已新建 " + name
    s.audit(sid, "授权工作区 " + op, "完成")
    return s.clean(result) or "空文件"


def scoped(store, sid):
    from core.conversation import current

    linked = current(store.db, sid)
    return bool(linked and linked["path"])


async def model_tool(run, name, args):
    """授权根与手输指令复用执行器，读取结果分享给模型前单独核对。"""
    fields = {"read": {"name"}, "write": {"name", "content"}, "shell": {"command"}}
    if (
        not isinstance(args, dict)
        or set(args) != fields[name]
        or any(
            not isinstance(v, str)
            or not v.strip()
            or len(v) > 12000
            or run.store.clean(v) != v
            for v in args.values()
        )
    ):
        raise ValueError("工具参数无效，请核对文件名、正文或命令")
    if name != "shell" and (
        "\n" in args["name"] or (name == "write" and " " in args["name"])
    ):
        raise ValueError("请使用不含空格的相对文件名")
    command = {"read": "/读取 ", "write": "/写入 ", "shell": "/命令 "}[name] + args.get(
        "name", args.get("command", "")
    )
    if name == "write":
        command += " " + args["content"]
    row = grant(run.store, run.sid)
    if row is None:
        raise ValueError("目录未授权或授权已过期，请用 /目录 重新授权")
    result = await local(run, command)
    if name != "write":
        await approve(
            run,
            "share_result",
            {
                "接收模型": run.store.provider_source(run.provider),
                "操作": command,
                "发送内容": result,
            },
        )
        if row != grant(run.store, run.sid):
            raise ValueError("授权已变化，未分享")
    return result
