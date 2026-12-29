"""从当前过滤快照启动断网验收实例并导出非敏感截图。"""

import asyncio
import json
from pathlib import Path
import sys
import tempfile
from pi_bridge import runtime_review, workspace


async def main(out):
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        workspace.snapshot(workspace.BASE, root, workspace.BASE / "data")
        runtime_review.add_assets(root, workspace.BASE)
        report = await runtime_review.verify(root, out)
        (out / "health.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2)
        )
        print(report)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
