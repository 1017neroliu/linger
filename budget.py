import json
from contextvars import ContextVar
from datetime import date
from uuid import uuid4

from pydantic import BaseModel, Field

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
    daily = store.rows(
        "SELECT day,sum(tokens) tokens,sum(cost) cost,count(*) calls,sum(estimated) estimated FROM usage GROUP BY day ORDER BY day DESC LIMIT 14"
    )
    tasks = store.rows(
        "SELECT scope,provider,model,sum(tokens) tokens,sum(cost) cost FROM usage WHERE day=? GROUP BY scope,provider,model ORDER BY max(id) DESC LIMIT 30",
        date.today().isoformat(),
    )
    pi = store.rows(
        "SELECT substr(stamp,1,10) day,sum(tokens) tokens,count(*) calls FROM pi_usage GROUP BY day ORDER BY day DESC LIMIT 14"
    )
    return dict(limits=limits, days=daily, tasks=tasks, pi=pi)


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
                raise BudgetExceeded("今日 Pi 费用未知，无法执行统一金额上限，未发起请求")
        per_task = limits["per_task"]
        self.rate = (
            limits["rate"] / 1_000_000
            if store.provider_kind(provider) == "openai" or provider.startswith(("rerank:","embedding:"))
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
        self.id = store.db.execute(
            "INSERT INTO usage(day,scope,provider,model,tokens,cost,estimated) VALUES(?,?,?,?,?,?,1)",
            (day, run, provider, body["model"], self.tokens, self.tokens * self.rate),
        ).lastrowid

    def settle(self, usage):
        n = usage.get("total_tokens") if isinstance(usage, dict) else None
        if isinstance(n, int) and not isinstance(n, bool) and 0 < n < 10**10:
            self.store.db.execute(
                "UPDATE usage SET tokens=?,cost=?,estimated=0 WHERE id=?",
                (n, n * self.rate, self.id),
            )
