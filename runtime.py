"""运行日志只记录组件生命周期及错误类型。"""

import asyncio
import logging
from logging.handlers import RotatingFileHandler


def runtime_log(root):
    path = root / "runtime.log"
    if path.is_symlink():
        raise ValueError("运行日志路径不可用")
    logger = logging.Logger("linger.runtime")
    handler = RotatingFileHandler(
        path, maxBytes=1024 * 1024, backupCount=3, encoding="utf8"
    )
    path.chmod(0o600)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


async def supervise(app, jobs, log):
    while True:
        app.state.restarting = False
        try:
            await jobs.serve()
        except Exception as exc:
            log.error("调度器中断 %s", type(exc).__name__)
        app.state.restarting = True
        record = getattr(asyncio.current_task(), "linger_worker", None)
        if record is not None:
            record.update(state="等待重启", error="调度循环中断")
        await asyncio.sleep(3)
        if record is not None:
            record["restarts"] += 1
        jobs.recover()
        log.info("重新启动调度器")


def owner(root):
    """服务与私有快照互斥。独立于恢复队列持有的目录锁。"""
    import fcntl
    import os

    fd = os.open(root / ".service.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    handle = os.fdopen(fd, "r+b")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise RuntimeError("本机资料库已有调度服务或快照任务") from exc
    return handle


def success():
    import time

    task = asyncio.current_task()
    worker = getattr(task, "linger_worker", None)
    if worker is not None:
        worker.update(last_success=time.time(), state="运行中", error="")


class Workers:
    def __init__(self, app, log):
        self.log = log
        self.records = app.state.workers = {}
        self.tasks = []

    def start(self, name, factory, *args, optional=False):
        record = self.records[name] = dict(
            state="启动中",
            last_success=None,
            error="",
            restarts=0,
            restart="异常后 3 秒" if not optional else "手动重启",
            stop_order=len(self.tasks) + 1,
        )

        async def run():
            asyncio.current_task().linger_worker = record
            try:
                while True:
                    try:
                        record["state"] = "运行中"
                        await factory(*args)
                        if optional:
                            record["state"] = (
                                "降级"
                                if "不可用" in args[0].embedding_status
                                else "未启用"
                            )
                            return
                        raise RuntimeError("后台任务提前退出")
                    except Exception as exc:
                        record.update(
                            state="降级" if optional else "等待重启",
                            error=type(exc).__name__,
                        )
                        self.log.error("%s 中断 %s", name, type(exc).__name__)
                        if optional:
                            return
                        await asyncio.sleep(3)
                        record["restarts"] += 1
            finally:
                if record["state"] not in ("未启用", "降级"):
                    record["state"] = "停止"

        task = asyncio.create_task(run(), name=name)
        self.tasks.append(task)
        return task

    async def stop(self):
        for task in self.tasks:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
