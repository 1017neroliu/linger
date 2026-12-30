"""从给定的旧源码目录生成合成资料，演练原地升级、逻辑导入和快照恢复。"""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import discovery
import maintenance
from core.private_snapshot import copy_private
from jobs import Jobs
from storage import Store


OLD = """
import sys, time, os
from pathlib import Path
import maintenance,discovery
from storage import Store
from jobs import Jobs
s=Store(Path(os.environ['LINGER_DATA']))
Jobs(s)
discovery.init(s)
s.db.execute("INSERT INTO sessions VALUES(1,'旧版演练')")
s.db.execute("INSERT INTO goals VALUES(1,1,'旧目标','准备',0)")
s.db.execute("INSERT INTO jobs(id,sid,kind,text,due,cron,quiet,status) VALUES(1,1,'reminder','交稿',?,'0 8 * * *',1,'等待中')",(time.time()+86400,))
(s.workspace/'sample.txt').write_text('仅合成材料')
Path(sys.argv[1]).write_bytes(maintenance.export(s,'temporary-test-only'))
s.db.close()
"""


def drill(old):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        source = root / "source"
        export = root / "sample.lgr"
        subprocess.run(
            [sys.executable, "-c", OLD, str(export)],
            cwd=old,
            check=True,
            env=dict(os.environ, PYTHONPATH=".", LINGER_DATA=str(source)),
        )
        copy_private(source, root / "before")
        maintenance.restore(
            export.read_bytes(), "temporary-test-only", root / "logical"
        )
        copy_private(root / "before", root / "restore")
        for name in ("source", "logical", "restore"):
            for _ in range(2):
                s = Store(root / name)
                Jobs(s)
                discovery.init(s)
                assert s.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert s.rows("SELECT title FROM goals") == [dict(title="旧目标")]
                assert s.rows("SELECT text,quiet FROM jobs") == [
                    dict(text="交稿", quiet=1)
                ]
                assert (s.workspace / "sample.txt").read_text() == "仅合成材料"
                s.db.close()
        print("旧版资料库、逻辑备份和私有快照两次启动通过")


if __name__ == "__main__":
    drill(Path(sys.argv[1]).resolve())
