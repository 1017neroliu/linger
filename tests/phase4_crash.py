"""只在临时目录中模拟发布进程于首次文件替换后突然退出。"""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from app import create_app
from pi_bridge import releases, workspace
from storage import Store


def interrupt(project, data):
    workspace.BASE = project
    store = Store(data)
    run = SimpleNamespace(store=store, root=project, sid=1)
    changes = {
        Path("web/style.css"): ("original A", "next A"),
        Path("web/themes.css"): ("original B", "next B"),
    }
    with releases.lock(store):
        releases.prepare(
            run,
            changes,
            before="base",
            version="candidate",
            baseline={},
            candidate={},
            report={},
        )
        releases.apply(store, Path("web/style.css"), "original A", "next A")
        os._exit(73)


async def drill(root):
    project, data = root / "project", root / "private"
    (project / "web").mkdir(parents=True)
    a, b = project / "web/style.css", project / "web/themes.css"
    a.write_text("original A")
    b.write_text("original B")
    proc = subprocess.run(
        [sys.executable, __file__, "interrupt", str(root)], timeout=15
    )
    assert proc.returncode == 73
    assert a.read_text() == "next A" and b.read_text() == "original B"
    records = [dict(stage="进程突然退出", files=[a.read_text(), b.read_text()])]
    workspace.BASE = project
    os.environ["LINGER_PI_PROJECTS"] = str(project)
    for i in range(2):
        app = create_app(data)
        async with app.router.lifespan_context(app):
            store = app.state.discovery.store
            assert a.read_text() == "original A" and b.read_text() == "original B"
            assert not list((data / "recovery").glob("*.pending"))
            assert (
                len(store.rows("SELECT * FROM audit WHERE action='自改中断恢复'")) == 1
            )
            records.append(
                dict(
                    stage=f"第 {i+1} 次启动",
                    files=[a.read_text(), b.read_text()],
                    recovery_count=1,
                )
            )
    print(json.dumps(records, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        root = Path(sys.argv[2])
        interrupt(root / "project", root / "private")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(drill(Path(tmp)))
