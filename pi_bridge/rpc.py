"""一次 Pi RPC 子进程的生命周期，不含项目审批与写回。"""

import asyncio
import json
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import budget


def executable():
    path = (
        os.getenv("LINGER_PI_BIN")
        or shutil.which("pi")
        or str(Path.home() / ".local/share/pi-node/current/bin/pi")
    )
    if (
        not os.path.isabs(path)
        or not os.path.isfile(path)
        or not os.access(path, os.X_OK)
    ):
        raise ValueError("找不到 Pi，请安装 Pi 或配置 LINGER_PI_BIN")
    return path


async def command(proc, **message):
    proc.stdin.write((json.dumps(message) + "\n").encode())
    await proc.stdin.drain()


async def timed_read(proc, timeout):
    # Python 3.10 的 wait_for 在读取和取消同时完成时可能吞掉取消。
    read = asyncio.create_task(proc.stdout.readline())
    try:
        done, _ = await asyncio.wait({read}, timeout=timeout)
        if not done:
            raise asyncio.TimeoutError
        return read.result()
    finally:
        if not read.done():
            read.cancel()
            await asyncio.gather(read, return_exceptions=True)


async def events(proc, timeout=900):
    while raw := await timed_read(proc, timeout):
        event = json.loads(raw)
        kind = event["type"]
        if kind == "response" and not event["success"]:
            raise ValueError("Pi 请求失败，请检查 Pi 默认模型和登录状态")
        if kind in ("extension_error", "extension_ui_request"):
            raise ValueError("Pi 扩展异常或请求了不支持的交互，任务已停止")
        yield event
        if kind == "agent_settled":
            return
    raise ValueError("Pi 意外退出，请检查 Pi 版本、Node 和模型配置")


async def stop(proc):
    if proc.returncode is not None:
        return
    try:
        await asyncio.wait_for(command(proc, type="abort"), 1)
        proc.stdin.close()
        await asyncio.wait_for(proc.communicate(), 2)
    except (OSError, asyncio.TimeoutError, RuntimeError):
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()


@asynccontextmanager
async def session(binary, extension, cwd, env, *options):
    proc = await asyncio.create_subprocess_exec(
        binary,
        "--offline",
        "--mode",
        "rpc",
        "--no-approve",
        "--no-context-files",
        "--no-extensions",
        "--no-skills",
        "--no-prompt-templates",
        "--no-themes",
        "--no-builtin-tools",
        "-e",
        str(Path(__file__).with_name(extension).resolve()),
        *options,
        cwd=cwd,
        env=env,
        umask=0o077,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=16 * 1024**2,
    )
    try:
        yield proc
    finally:
        await stop(proc)


class Meter:
    def __init__(self, run):
        self.run = run
        self.pending = None

    def reserve(self, reason):
        if self.pending is None:
            r = self.run
            self.pending = budget.pi_record(
                r.store, r.sid, r.label, r.trace_id, reason=reason
            )

    def settle(self, message):
        r = self.run
        budget.pi_record(
            r.store,
            r.sid,
            r.label,
            r.trace_id,
            message.get("usage"),
            pending=self.pending,
        )
        self.pending = None
