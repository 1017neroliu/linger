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
        await asyncio.sleep(3)
        jobs.store.db.execute("UPDATE jobs SET status='中断' WHERE status='运行中'")
        log.info("重新启动调度器")
