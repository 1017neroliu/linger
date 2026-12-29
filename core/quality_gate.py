"""仅接收独立验收产生的脱敏分数，不读取测试题、用户数据或密钥。"""

import json
from pathlib import Path
import os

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
    if not all(
        isinstance(report[k], str) and report[k].strip() for k in ("suite", "build")
    ):
        raise ValueError("缺少题集或构建标识")
    for row in report["cases"]:
        ident = row["id"]
        if (
            not isinstance(ident, str)
            or not ident.strip()
            or ident in cases
            or row["area"] not in AREAS
        ):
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
        eligible=all(v["after"] >= max(6, v["before"]) for v in result.values())
        and all(now[k][1] >= old[k][1] for k in old),
        areas=result,
    )


def assess(root, before, after):
    """仅从部署方指定的项目外目录加载分数，候选副本不能选择报告。"""
    directory = os.getenv("LINGER_EVAL_DIR")
    if directory is None:
        return {"状态": "未配置独立盲评，仅使用内置回归"}
    folder = Path(directory)
    if (
        not folder.is_absolute()
        or folder.resolve() != folder
        or folder.is_relative_to(root.resolve())
    ):
        raise ValueError("独立评分目录须为项目外的真实绝对路径")
    reports = []
    for build in (before, after):
        path = folder / (build + ".json")
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024**2:
            raise ValueError("缺少有效的独立验收报告：" + build)
        try:
            report = json.loads(path.read_text(encoding="utf8"))
            if report["build"] != build:
                raise ValueError("验收报告与构建指纹不一致")
            reports.append(report)
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("独立报告格式不正确") from exc
    try:
        result = compare(*reports)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("独立评分缺少必要字段") from exc
    if not result["eligible"]:
        raise ValueError("独立评估未达标或出现退化，不允许发布")
    import hashlib

    signature = hashlib.sha256(json.dumps(reports, sort_keys=True).encode()).hexdigest()
    return {"状态": "独立评分通过", "分项": result["areas"], "评分指纹": signature}
