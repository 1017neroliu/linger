"""独立评分命令行入口，使用与发布相同的校验逻辑。"""
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.quality_gate import AREAS, DIMENSIONS, compare, summarize

__all__ = ["AREAS", "DIMENSIONS", "compare", "summarize"]

if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("请提供两份独立验收的脱敏评分 JSON")
    result = compare(*(json.loads(Path(p).read_text()) for p in sys.argv[1:]))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["eligible"] and result["independent"] else 1)
