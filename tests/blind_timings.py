"""只读汇总验收方指定的真实任务。无模型请求，不导出描述、图层、图片或密钥。"""

import argparse
import json
import math
import sqlite3
from pathlib import Path


def summarize(db, keys):
    if len(keys) < 5 or len(set(keys)) != len(keys):
        raise ValueError("需要至少五个互不重复的新建任务 ID 或唯一前缀")
    trials = []
    seen = set()
    for key in keys:
        if len(key) < 8 or not all(c in "0123456789abcdef" for c in key):
            raise ValueError("请使用至少八位的任务 ID")
        rows = db.execute(
            "SELECT id,status,description,base,reference,ended-started FROM design_tasks WHERE id LIKE ?",
            (key + "%",),
        ).fetchall()
        if len(rows) != 1:
            raise ValueError(f"{key} 没有唯一匹配项")
        task, status, text, base, reference, elapsed = rows[0]
        if (
            elapsed is None
            or json.loads(base).get("kind") != "candidates"
            or json.loads(base).get("retry_of")
            or status == "cancelled"
            or reference
            or not text.strip()
            or text.strip() in seen
        ):
            raise ValueError(f"{key} 不是不同描述的已结束新建任务")
        seen.add(text.strip())
        events = db.execute(
            "SELECT ms,phase,chars,code FROM design_trace WHERE task=? ORDER BY id",
            (task,),
        ).fetchall()
        if (
            not events
            or not db.execute(
                "SELECT 1 FROM image_usage WHERE task=?",
                (task,),
            ).fetchone()
        ):
            raise ValueError(f"{key} 无 Workers AI 调用或阶段记录")
        trials.append(
            dict(
                id=task[:10],
                status=status,
                seconds=round(elapsed, 2),
                reference=bool(reference),
                description_chars=len(text),
                trace=events,
            )
        )
    times = sorted(t["seconds"] for t in trials if t["status"] == "done")
    return dict(
        attempts=len(trials),
        delivered=len(times),
        within180=sum(t <= 180 for t in times),
        success_seconds=times,
        p50=times[math.ceil(len(times) * 0.5) - 1] if times else None,
        p90=times[math.ceil(len(times) * 0.9) - 1] if times else None,
        trials=trials,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="+")
    parser.add_argument("--db", type=Path, default=Path("data/linger.sqlite"))
    args = parser.parse_args()
    conn = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    print(json.dumps(summarize(conn, args.ids), ensure_ascii=False, indent=2))
