"""仅接收独立验收产生的脱敏分数，不读取测试题、用户数据或密钥。"""

import json
from pathlib import Path
import sys

DIMENSIONS = {"relevance", "evidence", "usefulness", "restraint"}
AREAS = {
    "discovery",
    "profile",
    "root",
    "search",
    "subtask",
    "temporary",
    "ui",
    "rollback",
}


def summarize(report):
    cases = {}
    if not report["suite"] or not report["build"]:
        raise ValueError("缺少题集或构建标识")
    for row in report["cases"]:
        ident = row["id"]
        if not ident or ident in cases or row["area"] not in AREAS:
            raise ValueError("样本标识重复或范围未知")
        if row.get("critical") is not False or row.get("verified") is not True:
            raise ValueError("出现重大错误或未完成独立验收")
        scores = row["scores"]
        if set(scores) != DIMENSIONS or not all(
            type(x) in (int,) and 0 <= x <= 2 for x in scores.values()
        ):
            raise ValueError("评分必须为 0 至 2 的整数")
        cases[ident] = (row["area"], sum(scores.values()))
    if {v[0] for v in cases.values()} != AREAS:
        raise ValueError("覆盖不完整")
    return cases


def compare(base, new):
    old = summarize(base)
    now = summarize(new)
    if base["suite"] != new["suite"] or {k: v[0] for k, v in old.items()} != {
        k: v[0] for k, v in now.items()
    }:
        raise ValueError("两版题集或案例不一致")
    if base["build"] == new["build"]:
        raise ValueError("未提供独立候选版本")

    def avg(rows, area):
        points = [score for name, score in rows.values() if name == area]
        return sum(points) / len(points)

    result = {
        area: dict(before=avg(old, area), after=avg(now, area))
        for area in sorted(AREAS)
    }
    return dict(
        eligible=all(v["after"] >= max(6, v["before"]) for v in result.values()),
        areas=result,
    )


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("请提供两份独立验收的脱敏评分 JSON")
    result = compare(*(json.loads(Path(p).read_text()) for p in sys.argv[1:]))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["eligible"] else 1)
