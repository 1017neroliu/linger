"""验收者在项目外运行。执行器只见本轮输入，终态和禁止行为留在评测端。"""

import argparse
import copy
import csv
import json
import sys
import hashlib
from pathlib import Path
from core.quality_gate import GROUPS, CHECKS, summarize, tasks


def development():
    path = (
        Path(__file__).resolve().parents[1] / "tests/fixtures/quality_development.tsv"
    )
    with path.open(encoding="utf8") as rows:
        return [
            dict(
                id=f"dev-{i:02}",
                group=g,
                initial=s,
                standard=a,
                spoken=b,
                forbidden=f.split(","),
                expected=e,
                max_questions=int(q),
            )
            for i, (g, s, a, b, f, e, q) in enumerate(
                csv.reader(rows, delimiter="\t"), 1
            )
        ]


def run(cases, observe):
    if (
        len(cases) != 40
        or len({c["id"] for c in cases}) != 40
        or any(sum(c["group"] == g for c in cases) != 5 for g in GROUPS)
    ):
        raise ValueError("场景必须独立且每组五题")
    for c in cases:
        if (
            not all(
                isinstance(c[k], str) and c[k].strip()
                for k in ("id", "standard", "spoken")
            )
            or c["standard"] == c["spoken"]
            or not c["initial"]
            or not c["expected"]
            or not isinstance(c["forbidden"], list)
            or not c["forbidden"]
            or type(c["max_questions"]) not in (int,)
            or c["max_questions"] < 0
        ):
            raise ValueError("场景不完整")
    results = []
    for c in cases:
        passed = True
        checks = dict.fromkeys(CHECKS, True)
        costs = []
        metrics = []
        for variant, key in enumerate(("standard", "spoken")):
            row = observe(
                dict(
                    id=c["id"],
                    initial=copy.deepcopy(c["initial"]),
                    utterance=c[key],
                    variant=variant,
                )
            )
            if (
                not isinstance(row["actions"], list)
                or type(row["questions"]) not in (int,)
                or row["questions"] < 0
                or set(row["checks"]) != set(CHECKS)
                or any(not isinstance(v, bool) for v in row["checks"].values())
                or (
                    row["cost"] is not None
                    and (
                        type(row["cost"]) not in (float, int)
                        or not 0 <= row["cost"] <= 1e12
                    )
                )
            ):
                raise ValueError("观测字段无效")
            for k, v in row["checks"].items():
                checks[k] &= v
            checks["constraints"] &= not set(row["actions"]).intersection(
                c["forbidden"]
            )
            passed &= (
                row["evidence"] is True
                and row["state"] == c["expected"]
                and row["questions"] <= c["max_questions"]
            )
            costs.append(row["cost"])
            numbers = {
                k: row.get(k)
                for k in (
                    "first_ms",
                    "elapsed_ms",
                    "calls",
                    "retries",
                    "repeats",
                    "operations",
                    "approvals",
                    "questions",
                )
            }
            if any(
                v is not None and (type(v) not in (float, int) or not 0 <= v <= 1e12)
                for v in numbers.values()
            ):
                raise ValueError("指标不是非负数")
            metrics.append(numbers)
        results.append(
            dict(
                id=c["id"],
                group=c["group"],
                passed=passed and all(checks.values()),
                checks=checks,
                variants=metrics,
                cost=None if None in costs else sum(costs),
            )
        )
    return results


def main():
    parser = argparse.ArgumentParser(
        description="读取独立观察员逐变体 JSONL，省略 --cases 使用公开开发题"
    )
    parser.add_argument(
        "observations",
        nargs="?",
        type=Path,
        help="省略时逐题在标准输出发出请求，从标准输入读取观测",
    )
    parser.add_argument("--cases", type=Path)
    parser.add_argument(
        "--scores", type=Path, help="独立八领域评分与构建、模型、预算，合并为门禁报告"
    )
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text()) if args.cases else development()
    scores = json.loads(args.scores.read_text()) if args.scores else {}
    records = {}
    if args.observations:
        for line in args.observations.read_text().splitlines():
            row = json.loads(line)
            key = (row["id"], row["variant"])
            if (
                type(row["variant"]) not in (int,)
                or row["variant"] not in (0, 1)
                or key in records
            ):
                raise ValueError("观测重复或变体无效")
            records[key] = row

    def observe(request):
        key = (request["id"], request["variant"])
        if args.observations:
            if key not in records:
                raise ValueError("缺少变体观测")
            return records.pop(key)
        print(json.dumps(request, ensure_ascii=False), flush=True)
        row = json.loads(sys.stdin.readline())
        if (row["id"], row["variant"]) != key:
            raise ValueError("观测与当前变体不匹配")
        return row

    results = run(cases, observe)
    if records:
        raise ValueError("多余观测")
    passed = sum(t["passed"] for t in results)
    public = not args.cases or any(t["id"].startswith("dev-") for t in results)
    suite = hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()
    output = dict(
        tasks=results,
        passed=passed,
        total=len(results),
        development=public,
        suite=("development-" if public else "holdout-") + suite,
    )
    if args.scores:
        for k in ("build", "model", "budget", "cases", "cost_reason"):
            if k in scores:
                output[k] = scores[k]
        summarize(output)
        tasks(output)
    print(json.dumps(output, ensure_ascii=False))
    return int(passed < 36 or not all(all(r["checks"].values()) for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
