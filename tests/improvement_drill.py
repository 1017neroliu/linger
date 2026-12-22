"""真实项目快照与隔离回归。拒绝落地，不发出模型请求。"""

import asyncio
from pathlib import Path
import tempfile
import agent
from storage import Store
from pi_bridge import improvement, workspace


async def drill(tmp):
    copy = tmp / "copy"
    copy.mkdir()
    store = Store(tmp / "data")
    original = workspace.snapshot(workspace.BASE, copy, store.root)
    rel = Path("memory/context.py")
    (copy / rel).write_text(original[rel] + "\n# 临时等价候选，验证审批拒绝。\n")

    class Review:
        root = workspace.BASE
        sid = 1

        def record(self, role, value):
            print(value, flush=True)

        async def approve(self, tool, **args):
            if tool == "pi_verify":
                return
            assert tool == "pi_edit"
            print(args["原版"], args["候选"], flush=True)
            raise agent.Declined("演练拒绝")

    review = Review()
    review.store = store
    try:
        await improvement.evaluate(review, copy, original)
    except agent.Declined:
        pass
    else:
        raise AssertionError("缺少写回审批")
    assert (workspace.BASE / rel).read_text() == original[rel]
    assert not (store.root / "recovery").exists()
    store.db.close()
    print("已拒绝 · 原文件未变化")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        asyncio.run(drill(Path(temp)))
