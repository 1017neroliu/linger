import asyncio
import logging
import sqlite3
import time
from datetime import datetime
from typing import Literal

from core import agenda, notification_policy
from core.agenda import next_due
from pydantic import BaseModel, Field

import budget
from core import workflows, goal_service
import continuity
import studio
from agent import MODEL_TIMEOUT, model, safe_chunk


AGENT_TIMEOUT = MODEL_TIMEOUT


class Job(BaseModel):
    sid: int = 0
    kind: Literal["reminder", "agent"]
    text: str = Field(min_length=1, max_length=4000)
    provider: str = Field(
        "offline", pattern=r"^(?:offline|openai|ollama|profile:[1-9]\d*)$"
    )
    due: float | None = None
    cron: str = Field("", max_length=80)
    quiet: bool = False


def parse_plan(kind, when, text, provider, sid):
    if kind not in ("reminder", "agent") or not 0 < len(text.strip()) <= 4000:
        raise ValueError("任务类型或内容不正确")
    due = None
    expr = ""
    if when != "now":
        if len(when.split()) == 5 and len(when) <= 80:
            next_due(when, time.time())
            expr = when
        else:
            stamp = datetime.fromisoformat(when)
            if not stamp.tzinfo:
                raise ValueError("提醒时间必须含时区")
            due = stamp.timestamp()
    return Job(kind=kind, text=text, provider=provider, sid=sid, cron=expr, due=due)


class Jobs:
    def __init__(self, store):
        self.store = store
        self.online_since = time.time()
        self.running = {}
        self.presence = None
        self.progress = {}
        studio.init(store)
        store.db.executescript(
            """
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,sid INTEGER,kind TEXT,text TEXT,provider TEXT,target TEXT,due REAL,cron TEXT,quiet INTEGER,status TEXT,result TEXT DEFAULT '',runs INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS job_parts(job INTEGER PRIMARY KEY,body TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS clear_job_delivery AFTER DELETE ON jobs BEGIN
          DELETE FROM reminder_delivery WHERE activity_id IN
            (SELECT activity_id FROM reminder_occurrences WHERE job_id=old.id);
        END;

        """
        )

        store.db.executescript(workflows.SCHEMA)
        self.recover()

    def recover(self):
        workflows.recover(self.store.db)
        store = self.store
        for j in store.rows("SELECT * FROM jobs WHERE status='运行中'"):
            with store.db as db:
                db.execute("BEGIN IMMEDIATE")
                # 本机提醒的入箱与完成原子提交。外部分析结果未知，继续要求人工核对。
                if j["kind"] == "reminder" and j["due"] is not None:
                    if db.execute(
                        "UPDATE jobs SET status='等待中' WHERE id=? AND status='运行中' AND due=?",
                        (j["id"], j["due"]),
                    ).rowcount:
                        store.audit(j["sid"], f"任务 #{j['id']}", "恢复未入箱提醒")
                    continue
                if not db.execute(
                    "UPDATE jobs SET status='中断' WHERE id=? AND status='运行中'",
                    (j["id"],),
                ).rowcount:
                    continue
                item = store.notify(
                    j["sid"],
                    "任务中断",
                    j["text"],
                    "服务中断，请检查上次执行结果后决定是否重试。",
                )
                db.execute(
                    "INSERT INTO activity_links(item,job,runs) VALUES(?,?,?)",
                    (item, j["id"], j["runs"]),
                )
                store.audit(j["sid"], f"任务 #{j['id']}", "中断")

    def target(self, provider):
        return self.store.target(provider)

    def create(self, job):
        now = time.time()
        if not job.text.strip() or self.store.clean(job.text) != job.text:
            raise ValueError("任务为空或含敏感信息")
        if job.kind == "agent" and self.store.provider_kind(job.provider) in (
            None,
            "offline",
        ):
            raise ValueError("后台分析需要选择模型")
        if job.quiet and (job.kind != "agent" or not job.cron):
            raise ValueError("只有定期分析可以设置结果不变时静默")
        if job.cron and job.due is not None:
            raise ValueError("只能选择一种计划")
        due = next_due(job.cron, now) if job.cron else job.due
        if due is not None and not now < due < 32503680000:
            raise ValueError("请选择未来时间")
        sid = job.sid
        if sid and not self.store.rows("SELECT id FROM sessions WHERE id=?", sid):
            raise ValueError("会话不存在")
        if not sid:
            sid = self.store.db.execute(
                "INSERT INTO sessions(title) VALUES(?)", ("任务 · " + job.text[:22],)
            ).lastrowid
        ident = self.store.db.execute(
            "INSERT INTO jobs(sid,kind,text,provider,target,due,cron,quiet,status) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                sid,
                job.kind,
                job.text,
                job.provider,
                self.target(job.provider),
                due or now,
                job.cron,
                job.quiet,
                "等待中",
            ),
        ).lastrowid
        self.store.audit(sid, f"任务 #{ident}", "创建")
        return dict(id=ident, sid=sid)

    def retry(self, ident, runs, resume=False, again=False):
        row = self.store.db.execute(
            (
                "SELECT * FROM jobs WHERE id=? AND runs=? AND (status IN ('完成','失败','中断') OR (status='等待中' AND cron!='' AND runs>0))"
                if again
                else "SELECT * FROM jobs WHERE id=? AND kind='agent' AND status IN ('失败','中断') AND runs=? AND cron=''"
            ),
            (ident, runs),
        ).fetchone()
        if not row or ident in self.running:
            raise ValueError("任务状态已改变，请刷新任务中心")
        if row["kind"] == "agent" and self.target(row["provider"]) != row["target"]:
            raise ValueError("模型配置已变化，请重新创建任务")
        goal_service.validate_job(self.store, row)
        draft = self.store.db.execute(
            "SELECT draft,revision FROM writing WHERE job=?", (ident,)
        ).fetchone()
        if draft:
            latest = self.store.db.execute(
                "SELECT coalesce(max(revision),0) FROM versions WHERE draft=?",
                (draft["draft"],),
            ).fetchone()[0]
            busy = self.store.db.execute(
                "SELECT 1 FROM writing JOIN jobs ON jobs.id=writing.job WHERE draft=? AND status IN ('等待中','运行中')",
                (draft["draft"],),
            ).fetchone()
            if (
                again
                and row["status"] == "完成"
                and latest == draft["revision"] + 1
                and not busy
            ):
                self.store.db.execute(
                    "UPDATE writing SET revision=? WHERE job=?", (latest, ident)
                )
            elif latest != draft["revision"] or busy:
                raise ValueError("已有新版本或生成任务，请在工作台查看最新进度")
        if resume:
            if not self.store.rows("SELECT 1 FROM job_parts WHERE job=?", ident):
                raise ValueError("没有可用断点")
        else:
            self.store.db.execute("DELETE FROM job_parts WHERE job=?", (ident,))
        self.store.db.execute(
            "UPDATE jobs SET status='等待中',due=?,result='' WHERE id=?",
            (time.time(), ident),
        )
        self.store.audit(
            row["sid"], f"任务 #{ident}", "手动续写" if resume else "手动重试"
        )

    def stop_revoked_goals(self):
        # 先提交撤销，再停止仍在运行的协程。晚到的返回值受 finish 的状态条件保护。
        for ident, task in list(self.running.items()):
            if self.store.rows(
                "SELECT 1 FROM goal_grants WHERE job=? AND revoked=1", ident
            ):
                task.cancel()

    async def cancel(self, ident):
        changed = self.store.db.execute(
            "UPDATE jobs SET status='已取消' WHERE id=? AND status IN ('等待中','运行中','已暂停')",
            (ident,),
        ).rowcount
        if not changed:
            raise ValueError("任务已经结束")
        task = self.running.get(ident)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.store.audit(None, f"任务 #{ident}", "取消")

    async def answer(self, j):
        budget.scope.set(f"任务 #{j['id']} · 第 {j['runs']+1} 次")
        if j["kind"] == "watch":
            return await studio.inspect_watch(self.store, j)
        if j["kind"] == "curate":
            return studio.curate(self.store)
        if j["kind"] == "reminder":
            return j["text"]
        if self.target(j["provider"]) != j["target"]:
            raise ValueError("模型设置已改变，请重新创建任务")
        goal_service.validate_job(self.store, j)
        parts = j["parts"]
        messages = [{"role": "user", "content": j["text"]}]
        previous = self.store.rows("SELECT body FROM job_parts WHERE job=?", j["id"])
        if previous:
            parts.append(previous[0]["body"])
            messages.extend(continuity.continuation(parts[0]))
        pending = ""
        saved = 0
        received = 0
        try:
            async for kind, value in model(self.store, j["provider"], messages, False):
                if kind != "text" or not value:
                    continue
                chunk, pending = safe_chunk(self.store, pending + value)
                if not chunk:
                    continue
                parts.append(chunk)
                received += len(chunk)
                self.progress[j["id"]] = received
                j["progress_at"] = time.monotonic()
                if j["progress_at"] - saved >= 0.5:
                    self.checkpoint(j)
                    saved = j["progress_at"]
            if pending:
                parts.append(pending)
                received += len(pending)
            if not received:
                raise ValueError("没有返回新正文")
            return self.store.clean("".join(parts))
        finally:
            self.checkpoint(j)

    def checkpoint(self, j):
        if not j["cron"] and j["parts"]:
            self.store.db.execute(
                "INSERT OR REPLACE INTO job_parts VALUES(?,?)",
                (j["id"], self.store.clean("".join(j["parts"]))),
            )

    async def execute(self, j):
        timeout = AGENT_TIMEOUT if j["kind"] == "agent" else 180
        j["parts"] = []
        self.progress[j["id"]] = 0
        try:
            j["progress_at"] = time.monotonic()
            result = await continuity.until_stalled(
                self.answer(j), timeout, lambda: j["progress_at"]
            )
            due = next_due(j["cron"], time.time()) if j["cron"] else None
            status = "等待中" if due else "完成"
        except Exception as exc:
            if isinstance(exc, asyncio.TimeoutError):
                result = f"已达到后台执行时限（{timeout} 秒），请缩小任务范围或手动重试"
            elif isinstance(exc, ValueError):
                result = self.store.clean(str(exc))
            else:
                result = f"后台处理失败（{type(exc).__name__}），请查看任务记录"
            if j["parts"]:
                partial = self.store.clean("".join(j["parts"]))
                result += f"\n已收到 {len(partial)} 字符，以下是未完成的内容，未保存为正式版本。\n{partial}"
            if j["kind"] == "watch":
                self.commit_result(
                    j,
                    result,
                    next_due(j["cron"], time.time()),
                    "巡检超时" if isinstance(exc, asyncio.TimeoutError) else "巡检失败",
                )
                return
            due, status = None, "失败"
            if j["kind"] == "agent" and j["cron"]:
                status = "已暂停"
                if self.target(j["provider"]) != j["target"]:
                    result += "。计划已暂停，请核对模型并重新创建。"
                else:
                    try:
                        due = next_due(j["cron"], time.time())
                    except ValueError:
                        result += "。计划已暂停，请核对重复时间。"
                    else:
                        status = "分析失败"
                        result = (
                            f"本轮分析失败，不自动重试。下次按计划执行：{agenda.display(due)}。可在任务中心取消。\n"
                            + result
                        )
        finally:
            self.progress.pop(j["id"], None)
        try:
            self.commit_result(j, result, due, status)
        except ValueError as exc:
            self.commit_result(j, str(exc), None, "失败")

    def commit_result(self, j, result, due, status):
        scope = None
        # 在同一事务中关联通知，避免按全局最大编号推断任务归属。
        with self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            if status in ("巡检失败", "巡检超时", "分析失败", "已暂停"):
                if not db.execute(
                    "UPDATE jobs SET result=?,due=?,status=?,runs=runs+1 WHERE id=? AND status='运行中' AND runs=? AND due IS ?",
                    (
                        (
                            "检查失败，保留上次值：" + result
                            if status.startswith("巡检")
                            else result
                        ),
                        due,
                        "已暂停" if status == "已暂停" else "等待中",
                        j["id"],
                        j["runs"],
                        j["due"],
                    ),
                ).rowcount:
                    return
                item = self.store.notify(j["sid"], status, j["text"], result)
            else:
                item = self.finish(j, result, due, status)
                if item is False:
                    return
            if item is not None:
                self.link(j, item)
                if j["kind"] == "reminder" and status in ("等待中", "完成"):
                    fired_at = time.time()
                    agenda.record(db, j, item, fired_at)
                    policy = notification_policy.state(db)
                    scope = notification_policy.delivery(policy, fired_at)
                    try:
                        db.execute(
                            "INSERT INTO reminder_delivery(activity_id,scope,cap,start,end) VALUES(?,?,?,?,?)",
                            (item, scope, policy["cap"], policy["start"], policy["end"]),
                        )
                    except sqlite3.Error:
                        if not db.in_transaction:
                            raise
                        logging.warning("未记录提醒的网页提示策略")
                if j['kind'] == 'reminder' and status != '失败':
                    from core import quality_events
                    quality_events.reminder(self.store, j, item, self.online_since)
            self.store.audit(j["sid"], f"任务 #{j['id']}", status)
        if item is not None and self.presence:
            scope = scope or notification_policy.delivery(
                notification_policy.state(self.store.db), time.time()
            )
            if scope == "all" or (scope == "reminders" and j["kind"] == "reminder"):
                self.presence.publish(dict(state="delivery", tool=""))

    def link(self, j, item):
        self.store.db.execute(
            "INSERT INTO activity_links(item,job,runs) VALUES(?,?,?)",
            (item, j["id"], j["runs"] + 1),
        )

    def finish(self, j, result, due, status):
        ident = j["id"]
        if (
            j["kind"] == "reminder"
            and self.store.db.execute(
                "SELECT 1 FROM reminder_occurrences WHERE job_id=? AND scheduled_at=?",
                (ident, j["due"]),
            ).fetchone()
        ):
            # 恢复时游标可能回到已送达的时刻，仅推进游标，不重复计数或入箱。
            self.store.db.execute(
                "UPDATE jobs SET status=?,due=? WHERE id=? AND status='运行中' AND runs=? AND due=?",
                (status, due, ident, j["runs"], j["due"]),
            )
            return False
        if not self.store.db.execute(
            "UPDATE jobs SET status=?,due=?,result=?,runs=runs+1 WHERE id=? AND status='运行中' AND runs=? AND due IS ?",
            (status, due, result, ident, j["runs"], j["due"]),
        ).rowcount:
            return False
        if status != "失败":
            self.store.db.execute("DELETE FROM job_parts WHERE job=?", (ident,))
        if status != "失败" and j["kind"] == "watch":
            return studio.finish_watch(self.store, j, result)
        if status != "失败" and j["kind"] == "curate" and result == "没有新增条目":
            return
        if (
            status != "失败"
            and (item := studio.finish_draft(self.store, j, result)) is not None
        ):
            return item
        if j["kind"] == "reminder" and status != "失败":
            if time.time() - j["due"] > 3:
                result = (
                    f"延迟补发 · 原定 {agenda.display(j['due'])}。"
                    + ("错过多轮时只补发一次。" if j["cron"] else "")
                    + "\n"
                    + result
                )
        if not (
            j["kind"] == "agent"
            and j["quiet"]
            and j["runs"]
            and result == j["result"]
            and status != "失败"
        ):
            label = {"reminder": "提醒", "curate": "记忆整理"}.get(
                j["kind"], "后台分析 · " + j["provider"]
            )
            return self.store.notify(
                j["sid"],
                (
                    label
                    if status != "失败"
                    else (
                        "执行超时"
                        if "时限" in result or "超时" in result
                        else "执行失败"
                    )
                ),
                j["text"][:65],
                result,
            )

    async def tracked(self, j):
        # 提醒只由已提交的动态触发提示，避免执行状态动画绕过静默。
        if j["kind"] == "reminder":
            return await self.execute(j)
        key = j["id"]
        if self.presence:
            self.presence.update(key, "background", j["kind"])
        try:
            await self.execute(j)
        finally:
            if self.presence:
                self.presence.update(key, "idle")

    def tick(self):
        workflows.tick(self)
        # 本机提醒不等待模型席位。每轮有界取数，避免积压独占事件循环。
        now = time.time()
        reminders = self.store.rows(
            "SELECT * FROM jobs WHERE kind='reminder' AND status='等待中' AND due<=? ORDER BY due,id LIMIT 32",
            now,
        )
        background = self.store.rows(
            "SELECT * FROM jobs WHERE kind!='reminder' AND status='等待中' AND due<=? ORDER BY due,id LIMIT ?",
            now,
            max(0, 4 - len(self.running)),
        )
        for j in reminders + background:
            ident = j["id"]
            if (
                ident in self.running
                or not self.store.db.execute(
                    "UPDATE jobs SET status='运行中' WHERE id=? AND status='等待中' AND due=?",
                    (ident, j["due"]),
                ).rowcount
            ):
                continue
            task = self.running[ident] = asyncio.create_task(self.tracked(j))
            task.add_done_callback(lambda _, key=ident: self.running.pop(key, None))

    async def serve(self):
        from core import decision_events
        next_prune = 0
        try:
            while True:
                self.tick()
                if time.monotonic() >= next_prune:
                    decision_events.prune(self.store)
                    next_prune = time.monotonic() + 3600
                from runtime import success
                success()
                await asyncio.sleep(0.5)
        finally:
            tasks = list(self.running.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
