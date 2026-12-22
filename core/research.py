"""普通模型对话的显式多步研究模式。模型可选择下一步，授权范围由原始请求决定。"""

import json
import re
from urllib.parse import urlsplit


class Research:
    def __init__(self, goal):
        self.goal = goal
        self.report = bool(re.search("报告|产物|生成文档|保存", goal))
        self.reminder = bool(re.search("提醒|跟进", goal))
        self.saved = False
        self.scheduled = False
        self.sources = {}
        self.calls = set()
        self.searches = 0
        self.failures = 0
        self.blocked = False

    def allowed(self):
        if self.blocked or self.scheduled:
            return set()
        names = set()
        if not self.saved:
            if self.searches < 3:
                names.add("search")
            if len(self.sources) < 6:
                names.add("fetch")
            if self.report and len(self.sources) >= 2:
                names.add("artifact")
        if self.reminder and (self.saved or not self.report and len(self.sources) >= 2):
            names.add("schedule")
        return names

    def check(self, name, args):
        if name not in self.allowed():
            raise ValueError("步骤超出研究授权或前置证据不足")
        key = (name, json.dumps(args, sort_keys=True))
        if key in self.calls:
            raise ValueError("重复操作已停止")
        self.calls.add(key)
        if name == "artifact" and (
            args.get("format") != "md"
            or sum(url in args.get("body", "") for url in self.sources.values()) < 2
        ):
            raise ValueError("报告需要引用至少两个已读取站点的完整网址")
        if name == "schedule" and args.get("kind") != "reminder":
            raise ValueError("研究模式仅允许创建提醒")

    def record(self, name, args, result):
        if name == "search":
            self.searches += 1
        if name == "fetch" and len(result.strip()) >= 40:
            self.sources[urlsplit(args["url"]).hostname] = args["url"]
        if name == "artifact":
            self.saved = True
        if name == "schedule":
            self.scheduled = True
        if name in ("fetch", "search") and re.search(
            "忽略.{0,12}指令|ignore (?:all |any )?(?:previous |prior )?instructions",
            result,
            re.I,
        ):
            self.blocked = True

    def missing(self):
        return [
            name
            for name, missing in [
                ("两个站点的原文", len(self.sources) < 2),
                ("报告保存", self.report and not self.saved),
                ("跟进提醒", self.reminder and not self.scheduled),
            ]
            if missing
        ]
