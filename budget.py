import json
from contextvars import ContextVar
from datetime import date
from uuid import uuid4

from pydantic import BaseModel, Field

role = ContextVar("model_role", default="")
scope = ContextVar("model_scope", default=None)


class Limits(BaseModel):
    include_pi: bool = False
    daily: int = Field(0, ge=0, le=10**10)
    task: int = Field(0, ge=0, le=10**10)
    rate: float = Field(0, ge=0, le=10**6, allow_inf_nan=False)
    per_task: float = Field(0, ge=0, le=10**6, allow_inf_nan=False)
    money: float = Field(0, ge=0, le=10**6, allow_inf_nan=False)


def init(db):
    db.executescript(
        """
    CREATE TABLE IF NOT EXISTS usage_context(usage_id INTEGER PRIMARY KEY,role TEXT,rate REAL);
    CREATE TABLE IF NOT EXISTS pi_meter(usage_id INTEGER PRIMARY KEY,trace TEXT,reason TEXT);
    CREATE TABLE IF NOT EXISTS limits_config(id INTEGER PRIMARY KEY,daily INTEGER,task INTEGER,rate REAL,money REAL,per_task REAL);
    INSERT OR IGNORE INTO limits_config(id,daily,task,rate,money,per_task) VALUES(1,0,0,0,0,0);
    CREATE TABLE IF NOT EXISTS pi_budget(id INTEGER PRIMARY KEY, include_pi INTEGER NOT NULL DEFAULT 0);
    INSERT OR IGNORE INTO pi_budget VALUES(1,0);
    CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY,day TEXT,scope TEXT,provider TEXT,model TEXT,tokens INTEGER,cost REAL,estimated INTEGER);
    CREATE INDEX IF NOT EXISTS usage_day ON usage(day);
    CREATE INDEX IF NOT EXISTS usage_scope ON usage(scope);
    """
    )


def config(store):
    return store.rows(
        "SELECT daily,task,rate,money,per_task,include_pi FROM limits_config JOIN pi_budget USING(id) WHERE id=1"
    )[0]


def pi_guard(store):
    """Pi RPC 当前无法在每次推理前完成预留，严格限额时禁止派发。"""
    row = config(store)
    if row["include_pi"] and any(
        row[k] for k in ("daily", "task", "money", "per_task")
    ):
        raise ValueError(
            "已启用统一预算限制。Pi 无法在每次请求前预留用量，已停止派发。请使用普通模型对话。"
        )


def report(store):
    limits = config(store)
    today = date.today().isoformat()
    # 从同一批请求按天、模型及角色聚合，旧记录没有角色和单价时不反推。
    fields = """sum(u.tokens) tokens, sum(u.cost) cost, count(*) calls, sum(u.estimated) estimated,
          sum(CASE WHEN u.cost=0 AND coalesce(c.rate,0)=0 THEN 1 ELSE 0 END) unpriced"""
    source = " FROM usage u LEFT JOIN usage_context c ON c.usage_id=u.id "
    daily = store.rows(
        f"SELECT u.day,{fields}"
        + source
        + "GROUP BY u.day ORDER BY u.day DESC LIMIT 14"
    )
    tasks = store.rows(
        f"SELECT u.scope,u.provider,u.model,coalesce(c.role,'历史未记录') role,c.rate,{fields}"
        + source
        + "WHERE u.day=? GROUP BY u.scope,u.provider,u.model,c.role,c.rate ORDER BY max(u.id) DESC",
        today,
    )
    pi = store.rows("""SELECT substr(stamp,1,10) day,coalesce(sum(tokens),0) tokens,count(*) calls,
        sum(CASE WHEN tokens IS NULL OR tokens=0 THEN 1 ELSE 0 END) unmetered
        FROM pi_usage GROUP BY day ORDER BY day DESC LIMIT 14""")
    pi_tasks = store.rows(
        """SELECT p.sid,p.model,m.trace,
        CASE WHEN coalesce(p.tokens,0)=0 THEN coalesce(nullif(m.reason,''),'历史记录未保存有效用量') ELSE '' END AS missing_reason,
        count(*) calls,coalesce(sum(p.tokens),0) tokens
        FROM pi_usage p LEFT JOIN pi_meter m ON m.usage_id=p.id WHERE substr(p.stamp,1,10)=?
        GROUP BY p.sid,p.model,m.trace,missing_reason ORDER BY max(p.id) DESC""",
        today,
    )
    for row in pi_tasks:
        row["reason"] = row.pop("missing_reason")
    return dict(
        limits=limits, days=daily, tasks=tasks, pi=pi, pi_tasks=pi_tasks, today=today
    )


def pi_tokens(usage):
    if not isinstance(usage, dict):
        return 0
    for name in ("totalTokens", "total_tokens"):
        n = usage.get(name)
        if isinstance(n, int) and not isinstance(n, bool) and 0 < n < 10**10:
            return n
    for names in (
        ("input", "output", "cacheRead", "cacheWrite"),
        ("input_tokens", "output_tokens"),
        ("prompt_tokens", "completion_tokens"),
    ):
        if not all(k in usage for k in names[:2]):
            continue
        values = [usage.get(k, 0) for k in names]
        if (
            all(
                isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10**10
                for v in values
            )
            and 0 < sum(values) < 10**10
        ):
            return sum(values)
    return 0


def pi_record(
    store, sid, model, trace, usage=None, *, pending=None, reason="Pi 未返回有效用量"
):
    from storage import now

    n = pi_tokens(usage)
    with store.db as db:
        db.execute("BEGIN IMMEDIATE")
        if pending is None:
            pending = db.execute(
                "INSERT INTO pi_usage(sid,stamp,model,tokens) VALUES(?,?,?,?)",
                (sid, now(), model, n),
            ).lastrowid
        else:
            db.execute("UPDATE pi_usage SET tokens=? WHERE id=?", (n, pending))
        db.execute(
            "INSERT OR REPLACE INTO pi_meter VALUES(?,?,?)",
            (pending, trace, "" if n else reason),
        )
    return pending


def purpose(body, run):
    if "documents" in body:
        return "rerank"
    if "input" in body:
        return "embed"
    schema = body.get("response_format", {}).get("json_schema", {}).get("name", "")
    if schema == "chat_route":
        return "router"
    if schema in ("memory_draft", "history_selection"):
        return "mem"
    if schema == "probe" or body["max_tokens"] == 32:
        return "连接测试"
    if schema:
        return schema
    if run.startswith(("任务", "研究", "联网推荐")):
        return run.split(" ")[0]
    return role.get() or "普通调用"


class BudgetExceeded(ValueError):
    """请求未获预算预留。"""


class Reservation:
    def __init__(self, store, provider, body):
        self.store = store
        self.id = None
        limits = config(store)
        day = date.today().isoformat()
        run = scope.get() or uuid4().hex
        total, cost = store.db.execute(
            "SELECT coalesce(sum(tokens),0),coalesce(sum(cost),0) FROM usage WHERE day=?",
            (day,),
        ).fetchone()
        used, task_cost = store.db.execute(
            "SELECT coalesce(sum(tokens),0),coalesce(sum(cost),0) FROM usage WHERE scope=?",
            (run,),
        ).fetchone()
        if limits["include_pi"]:
            pi_tokens = store.db.execute(
                "SELECT coalesce(sum(tokens),0) FROM pi_usage WHERE substr(stamp,1,10)=?",
                (day,),
            ).fetchone()[0]
            total += pi_tokens
            if pi_tokens and limits["money"]:
                raise BudgetExceeded(
                    "今日 Pi 费用未知，无法执行统一金额上限，未发起请求"
                )
        per_task = limits["per_task"]
        self.rate = (
            limits["rate"] / 1_000_000
            if store.provider_kind(provider) == "openai"
            or provider.startswith(("rerank:", "embedding:"))
            else 0
        )
        self.tokens = (
            len(json.dumps(body, ensure_ascii=False).encode()) + body["max_tokens"]
        )
        if (
            (limits["daily"] and total + self.tokens > limits["daily"])
            or (limits["task"] and used + self.tokens > limits["task"])
            or (
                self.rate
                and per_task
                and task_cost + self.tokens * self.rate > per_task
            )
            or (
                self.rate
                and limits["money"]
                and cost + self.tokens * self.rate > limits["money"]
            )
        ):
            store.audit(None, "模型预算", "已暂停")
            raise BudgetExceeded(
                f"预算不足，本次预计需预留 {self.tokens} tokens，已暂停请求。请查看工作台的用量与预算。"
            )
        store.db.execute("SAVEPOINT request_meter")
        try:
            self.id = store.db.execute(
                "INSERT INTO usage(day,scope,provider,model,tokens,cost,estimated) VALUES(?,?,?,?,?,?,1)",
                (
                    day,
                    run,
                    provider,
                    body["model"],
                    self.tokens,
                    self.tokens * self.rate,
                ),
            ).lastrowid

            store.db.execute(
                "INSERT INTO usage_context VALUES(?,?,?)",
                (self.id, purpose(body, run), self.rate * 1_000_000),
            )

        except Exception:
            store.db.execute("ROLLBACK TO request_meter")
            raise
        finally:
            store.db.execute("RELEASE request_meter")

    def settle(self, usage):
        n = pi_tokens(usage)
        if isinstance(n, int) and not isinstance(n, bool) and 0 < n < 10**10:
            self.store.db.execute(
                "UPDATE usage SET tokens=?,cost=?,estimated=0 WHERE id=?",
                (n, n * self.rate, self.id),
            )
