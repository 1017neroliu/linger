"""普通聊天中的显式本地计划。只有用户输入能指定能力和文件范围。"""

import re
from core import receipts

LABELS = {
    "时间": "time",
    "读取": "read",
    "回忆": "recall",
    "报告": "artifact",
    "写入": "write",
    "提醒": "schedule",
}
READS = {"time", "read", "recall"}


class Execution:
    def __init__(self, text):
        match = re.fullmatch(r"/执行\s+(\S+)\s+(.+)", text, re.S)
        if not match:
            raise ValueError("示例：/执行 读取,报告 读取「周报.md」并整理为报告")
        names = re.split("[,，、]", match[1])
        self.goal = match[2]
        if any(n not in LABELS for n in names) or len(set(names)) != len(names):
            raise ValueError("请从时间、读取、回忆、报告、写入、提醒中选择，不要重复")
        self.requested = {LABELS[n] for n in names}
        self.output = None
        source = self.goal
        if "write" in self.requested:
            outputs = re.findall(r"写入\s*「([^「」\n]+)」", source)
            if len(outputs) != 1:
                raise ValueError("请用“写入「文件名」”标明唯一目标")
            self.output = outputs[0]
            source = re.sub(r"写入\s*「[^「」\n]+」", "", source)
        self.files = set(re.findall(r"「([^「」\n]+)」", source))
        if "read" in self.requested and not 1 <= len(self.files) <= 6:
            raise ValueError("请用「文件名」指定 1 至 6 个普通工作区输入文件")
        self.done = set()
        self.inputs = {}
        self.read_files = set()
        self.approved_reads = {}
        self.failures = 0
        self.blocked = False
        self.plan = " → ".join(n for n, k in LABELS.items() if k in self.requested)
        self.memory = []
        self.target = ""
        self.order = []
        self.criteria = {}
        self.observations = []

    def set_outline(self, outline):
        self.order = [LABELS[s.name] for s in outline.ordered()]
        self.criteria = {LABELS[s.name]: s.check for s in outline.steps}

    def allowed(self):
        if self.blocked:
            return set()
        todo = self.requested - self.done
        if self.order and todo:
            return {next(tool for tool in self.order if tool in todo)}
        if todo & READS:
            return todo & READS
        for operation in ("artifact", "write", "schedule"):
            if operation in todo:
                return {operation}
        return set()

    def check(self, name, args):
        if name not in self.allowed():
            raise ValueError("此操作不在本轮授权范围内或尚未完成前置步骤")
        if (name == "read" and args.get("name") not in self.files) or (
            name == "write" and args.get("name") != self.output
        ):
            raise ValueError("只能访问指令中以「」指定的文件")
        if name == "read" and args["name"] in self.read_files:
            raise ValueError("同一文件不可重复读取")
        if name == "schedule" and (
            args.get("kind") != "reminder" or len(args.get("when", "").split()) == 5
        ):
            raise ValueError("多步执行仅支持单次提醒")

    def record(self, name, args, result):
        if name != "read" or self.files <= self.read_files:
            self.done.add(name)
        if name in READS and self.criteria:
            self.observations.append({"工具": name, "结果": result[:1200]})
        if name in READS and re.search(
            "忽略.{0,12}指令|ignore (?:all |any )?(?:previous |prior )?instructions",
            result,
            re.I,
        ):
            self.blocked = True

    def missing(self):
        return [
            label
            for label, tool in LABELS.items()
            if tool in self.requested - self.done
        ]


SCHEMA = receipts.SCHEMA + """
CREATE TABLE IF NOT EXISTS execution_runs(
 scope TEXT PRIMARY KEY,sid INTEGER,goal_mid INTEGER,mode TEXT,steps TEXT,state TEXT,created TEXT);
CREATE TABLE IF NOT EXISTS execution_links(parent TEXT PRIMARY KEY,child TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS execution_trace(
 scope TEXT,step INTEGER,tool TEXT,state TEXT,receipt TEXT,PRIMARY KEY(scope,step));
"""
TABLES = {"action_receipts", "execution_links", "execution_runs", "execution_trace"}


class Trace:
    """仅持久化动作与回执。终止后不自动重放已发生的副作用。"""

    def __init__(self, store, sid, scope, plan, parent=""):
        from storage import now

        self.db = store.db
        self.scope = scope
        self.step = 0
        self.db.execute(
            """INSERT INTO execution_runs SELECT ?,?,max(id),?,?,'进行中',? FROM messages WHERE sid=? AND role='user'""",
            (
                scope,
                sid,
                "本地执行" if isinstance(plan, Execution) else "多步研究",
                "、".join(plan.missing()),
                now(),
                sid,
            ),
        )

        if parent:
            if not self.db.execute(
                "INSERT OR IGNORE INTO execution_links VALUES(?,?)", (parent, scope)
            ).rowcount:
                self.finish("已取消", plan.missing())
                raise ValueError("该任务已接续，请检查最近记录")

    def begin(self, tool):
        self.step += 1
        self.db.execute(
            "INSERT INTO execution_trace VALUES(?,?,?,'待执行','')",
            (self.scope, self.step, tool),
        )

    def update(self, state, receipt=""):
        self.db.execute(
            "UPDATE execution_trace SET state=?,receipt=? WHERE scope=? AND step=?",
            (state, receipt, self.scope, self.step),
        )

    def finish(self, state, missing):
        self.db.execute(
            "UPDATE execution_runs SET state=?,steps=? WHERE scope=?",
            (state, "、".join(missing), self.scope),
        )
        self.db.execute(
            "UPDATE execution_trace SET state=? WHERE scope=? AND state IN ('待执行','等待确认','已批准')",
            (state, self.scope),
        )


def routes(app, store):
    @app.get("/api/executions")
    async def listing():
        rows = store.rows(
            """SELECT e.*,EXISTS(SELECT 1 FROM execution_links WHERE parent=e.scope) linked,substr(m.content,1,140) goal FROM execution_runs e LEFT JOIN messages m ON m.id=e.goal_mid AND m.sid=e.sid AND m.role='user' ORDER BY e.rowid DESC LIMIT 40"""
        )
        for row in rows:
            if row["mode"] == "后台分析":
                task = store.db.execute(
                    "SELECT trace,attempts,state FROM task_recovery WHERE scope=?", (row["scope"],)
                ).fetchone()
                if task:
                    row["recovery"] = dict(task)
                elif row["state"] in ("排队中", "分析中", "等待恢复"):
                    row.update(state="已停止", steps="恢复授权未随备份迁移")
            row["actions"] = store.rows(
                "SELECT step,tool,state,receipt FROM execution_trace WHERE scope=? ORDER BY step",
                row["scope"],
            )
            row["usage"] = store.rows(
                "SELECT count(*) calls,sum(tokens) tokens,sum(cost) cost,sum(estimated) estimates FROM usage WHERE scope=?",
                row["scope"],
            )[0]
        return rows
