"""可选单用户发布入口。合成请求先行，旧进程退出后才启动新写入者。"""

import asyncio
import fcntl
import os
from pathlib import Path
import signal
import sys
import tempfile
import time

import httpx
from fastapi import HTTPException

from core import quality_gate
from storage import Store
from . import improvement, releases, runtime_review, workspace


def request(store, key, version):
    with releases.lock(store):
        folder = releases.location(store)
        if any(
            any(folder.glob(pattern))
            for pattern in ("*.requested", "*.trial", "*.rollback", "*.pending")
        ):
            raise ValueError("已有灰度任务")
        path = folder / (key + ".staged")
        entry = releases.load(store, path, improvement.FILES)
        if not eligible(store, entry) or version != entry["version"]:
            raise ValueError("版本变化、缺少运行态验收或未启用托管服务")
        releases.move(path, ".requested")
        store.audit(None, "灰度申请 " + key, "已确认，等待预检")


def original_matches(store, entry):
    return set(entry.get("staged", {})) == set(entry["files"]) and all(
        workspace.current(workspace.BASE, Path(name), store.root) == record["old"]
        and releases.digest(entry["staged"][name]) == record["new"]
        for name, record in entry["files"].items()
    )


def eligible(store, entry):
    return bool(
        os.getenv("LINGER_MANAGED") == "1"
        and workspace.BASE in workspace.projects(store.root).values()
        and "运行态" in entry["candidate"]
        and entry.get("before")
        and entry.get("report", {}).get("可试用") is True
        and original_matches(store, entry)
    )


def routes(app, store, active):
    @app.post("/api/recovery/canary")
    async def activate(r: improvement.Restore):
        if (
            active
            or app.state.recovery_jobs
            or app.state.design_tasks
            or app.state.discovery.lock.locked()
        ):
            raise HTTPException(409, "请等待当前工作结束")
        try:
            request(store, r.key, r.version)
        except (ValueError, OSError) as exc:
            raise HTTPException(
                409, str(exc) if isinstance(exc, ValueError) else "无法提交灰度申请"
            ) from exc
        return True


class Supervisor:
    def __init__(self, store, folder, window=60, interval=2):
        self.store = store
        self.path = Path(folder) / "worker.sock"
        self.window = window
        self.interval = interval
        self.proc = None
        self.accepting = False
        self.connections = set()

    async def connect(self, reader, writer):
        if self.accepting:
            self.connections.add(writer)
            try:
                await runtime_review.relay(reader, writer, self.path)
            finally:
                self.connections.discard(writer)
        else:
            writer.write(
                b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 3\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
            await writer.drain()
            writer.close()

    async def start(self):
        if self.proc and self.proc.returncode is None:
            raise ValueError("旧实例尚未停止")
        self.path.unlink(missing_ok=True)
        self.proc = await asyncio.create_subprocess_exec(
            "/usr/bin/setpriv",
            "--pdeathsig",
            "KILL",
            "--",
            sys.executable,
            "-B",
            "-X",
            "pycache_prefix=" + str(self.path.parent / "cache"),
            "-m",
            "uvicorn",
            "app:create_app",
            "--factory",
            "--uds",
            str(self.path),
            "--no-access-log",
            "--log-level",
            "warning",
            cwd=workspace.BASE,
            env={
                **os.environ,
                "LINGER_MANAGED": "1",
                "LINGER_DATA": str(self.store.root),
            },
        )
        await runtime_review.ready(self.proc, self.path)
        self.accepting = True

    async def stop(self):
        self.accepting = False
        if self.proc:
            await runtime_review.stop(self.proc)
        for writer in list(self.connections):
            writer.close()

    def validate(self, entry, published=False):
        if workspace.BASE not in workspace.projects(self.store.root).values() or not (
            releases.available(self.store, entry)
            if published
            else original_matches(self.store, entry)
        ):
            raise ValueError("发布范围发生变化")
        if not entry.get("report", {}).get("可试用"):
            raise ValueError("缺少独立试用验收")
        if (
            quality_gate.assess(workspace.BASE, entry["before"], entry["version"])
            != entry["report"]
        ):
            raise ValueError("评分发生变化")

    async def preflight(self, entry):
        self.validate(entry)
        with tempfile.TemporaryDirectory(prefix="linger-project-") as tmp:
            folder = Path(tmp)
            files = workspace.snapshot(workspace.BASE, folder, self.store.root)
            if releases.build(files) != entry["before"]:
                raise ValueError("基线与批准版本不匹配")
            updates = {Path(name): value for name, value in entry["staged"].items()}
            improvement.snapshot(folder, updates)
            if releases.build({**files, **updates}) != entry["version"]:
                raise ValueError("项目快照与审批版本不匹配")
            runtime_review.add_assets(folder, workspace.BASE)
            await runtime_review.verify(folder)
            improvement.validate_baseline(self, files)

    @property
    def root(self):
        return workspace.BASE

    async def observe(self):
        deadline = time.monotonic() + self.window
        failures = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(self.interval)
            if self.proc.returncode is not None:
                raise ValueError("候选进程退出")
            try:
                state = await runtime_review.healthy(self.path)
                if state.get("server_errors", 0) >= 3:
                    raise RuntimeError("候选接口累计异常")
                failures = 0
            except (ValueError, OSError, httpx.HTTPError):
                failures += 1
                if failures >= 2:
                    raise ValueError("健康检查连续失败") from None
        if (await runtime_review.healthy(self.path)).get("server_errors", 0) >= 3:
            raise RuntimeError("候选接口异常")

    async def rollback(self, path):
        with releases.lock(self.store):
            entry = releases.load(self.store, path, improvement.FILES)
            self.accepting = False
            try:
                state = await runtime_review.healthy(self.path)
                if state["active"] or state["jobs"] or state.get("busy"):
                    raise ValueError("任务仍在运行")
                if workspace.BASE not in workspace.projects(
                    self.store.root
                ).values() or not releases.available(self.store, entry):
                    raise ValueError("恢复范围发生变化")
            except BaseException:
                self.accepting = True
                releases.move(path, ".release")
                raise
            path = releases.move(path, ".trial")
            await self.stop()
            releases.undo(self.store, path, entry)
            await self.start()
            self.store.audit(
                None, "手动服务回退 " + entry["key"], "稳定实例健康检查通过"
            )

    async def trial(self, path):
        store = self.store
        with releases.lock(store):
            entry = releases.load(store, path, improvement.FILES)
            try:
                await self.preflight(entry)
                self.accepting = False
                state = await runtime_review.healthy(self.path)
                if state["active"] or state["jobs"] or state.get("busy"):
                    raise ValueError("仍有运行中的任务")
                self.validate(entry)
            except BaseException:
                self.accepting = True
                releases.move(path, ".staged")
                store.audit(None, "灰度预检 " + entry["key"], "未切换")
                raise
            path = releases.move(path, ".trial")
            try:
                await self.stop()
                self.validate(entry)
                for name, value in entry["staged"].items():
                    releases.apply(
                        store, Path(name), entry["files"][name]["old"], value
                    )
                self.validate(entry, True)
                await self.start()
                await self.observe()
                self.validate(entry, True)
                releases.move(path, ".release")
                store.audit(None, "灰度通过 " + entry["key"], "健康观察通过")
            except BaseException:
                await self.stop()
                releases.undo(store, path, entry)
                store.audit(
                    None, "服务回滚 " + entry["key"], "已恢复文件，重新启动稳定版本"
                )
                await self.start()
                raise

    def recover(self):
        folder = releases.location(self.store)
        with releases.lock(self.store):
            for path in folder.glob("*.trial"):
                entry = releases.load(self.store, path, improvement.FILES)
                if workspace.BASE not in workspace.projects(self.store.root).values():
                    raise ValueError("上次灰度未结束且项目授权已变化")
                releases.undo(self.store, path, entry)
                self.store.audit(
                    None, "服务回滚 " + entry["key"], "上次灰度中断，启动前恢复稳定版本"
                )
            for path in folder.glob("*.requested"):
                releases.move(path, ".staged")
            for path in folder.glob("*.rollback"):
                releases.move(path, ".release")

    async def serve(self, port):
        folder = releases.location(self.store)
        server = await asyncio.start_server(self.connect, "127.0.0.1", port)
        async with server:
            self.recover()
            await self.start()
            while True:
                if self.proc.returncode is not None:
                    raise RuntimeError("服务进程退出")
                path = next(folder.glob("*.requested"), None) or next(
                    folder.glob("*.rollback"), None
                )
                if path:
                    try:
                        if path.suffix == ".rollback":
                            await self.rollback(path)
                        else:
                            await self.trial(path)
                    except Exception as exc:
                        self.store.audit(None, "灰度未通过", type(exc).__name__)
                        if not self.accepting:
                            raise
                await asyncio.sleep(1)


async def main():
    os.umask(0o077)
    root = Path(os.getenv("LINGER_DATA", workspace.BASE / "data")).absolute()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(
        root / ".supervisor.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    store = Store(root)
    with tempfile.TemporaryDirectory(prefix="linger-service-") as temp:
        service = Supervisor(store, temp)
        task = asyncio.create_task(service.serve(int(os.getenv("PORT", "8765"))))
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
        try:
            await task
        except asyncio.CancelledError:
            pass
        finally:
            await service.stop()
            store.db.close()
            os.close(fd)


if __name__ == "__main__":
    asyncio.run(main())
