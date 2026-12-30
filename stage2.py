import asyncio
import json
from contextlib import asynccontextmanager

from fastapi import HTTPException
from pydantic import BaseModel, Field

from core import proactive
import connectors
import runtime
from jobs import Job
from recall import ranked_search
from memory import candidates, index, semantic, embeddings


class Server(BaseModel):
    endpoint: str = Field(max_length=240)
    remove: bool = False


class Retry(BaseModel):
    resume: bool = False
    runs: int = Field(ge=0)


class Query(BaseModel):
    local_only: bool = False
    query: str = Field(min_length=1, max_length=200)


class Exclude(BaseModel):
    digest: str = Field(pattern="^[a-f0-9]{64}$")


def lifecycle(jobs):
    @asynccontextmanager
    async def lifespan(app):
        with runtime.owner(jobs.store.root):
            async with running(app):
                yield

    @asynccontextmanager
    async def running(app):
        log = runtime.runtime_log(jobs.store.root)
        log.info("服务启动")
        from pi_bridge import improvement, releases
        releases.recover(jobs.store, improvement.FILES)
        import time
        jobs.store.db.execute("UPDATE project_turns SET state='待核对',finished=? WHERE state='运行中'",(time.time(),))
        jobs.store.db.execute("UPDATE execution_runs SET state='中断待核' WHERE state='进行中'")
        jobs.store.db.execute("UPDATE execution_trace SET state='中断待核' WHERE state IN ('待执行','等待确认','已批准')")
        app.state.restarting = False
        from core import recovery, improvement_signals
        workers = runtime.Workers(app, log)
        workers.start('signals', improvement_signals.maintain, jobs.store, log)
        workers.start('recovery', recovery.maintain, app, jobs.store, log)
        app.state.scheduler = workers.start('scheduler', runtime.supervise, app, jobs, log)
        workers.start('extraction', candidates.maintain, jobs.store)
        workers.start('proactive', proactive.maintain, app, jobs)
        workers.start('news', app.state.news_watch.maintain)
        workers.start('index', index.maintain, jobs.store)
        workers.start('vectors', embeddings.maintain, jobs.store)
        workers.start('semantic', semantic.maintain, jobs.store, optional=True)
        discovery = getattr(app.state, "discovery", None)
        if discovery:
            workers.start('discovery', discovery.scheduler)
        try:
            yield
        finally:
            await workers.stop()
            pending = list(getattr(app.state, "design_tasks", {}).values())
            for work in pending:
                work.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            jobs.store.db.close()
            log.info("服务停止")
            for handler in log.handlers:
                handler.close()

    return lifespan


def routes(app, jobs):
    db = jobs.store
    candidates.routes(app,db)

    @app.get("/api/jobs")
    async def items():
        rows = db.rows(
            """SELECT id,sid,kind,text,provider,due,cron,quiet,status,result,runs,
            (SELECT max(scheduled_at) FROM reminder_occurrences WHERE job_id=jobs.id) scheduled_at
            FROM jobs ORDER BY id DESC"""
        )

        parts = {x["job"]: x["body"] for x in db.rows("SELECT * FROM job_parts")}
        for row in rows:
            if row["id"] in parts:
                row["saved"] = len(parts[row["id"]])
                if row["status"] in ("中断", "已取消"):
                    row["result"] = "未完成正文\n\n" + parts[row["id"]]
            if row["id"] in jobs.progress and row["kind"] == "agent":
                row["received"] = jobs.progress[row["id"]]
        return rows

    @app.post("/api/jobs/{ident}/confirm-reminder")
    async def confirm_reminder(ident: int, request: Retry):
        with db.db as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "UPDATE jobs SET quiet=0 WHERE id=? AND kind='reminder' AND quiet=1 AND runs=? AND status='等待中'",
                (ident, request.runs),
            ).rowcount:
                raise HTTPException(409, "提醒已变化，请刷新后重新核对")
            db.audit(None, f"提醒 #{ident}", "已确认移除旧的结果去重选项")
        return True

    @app.post("/api/jobs/{ident}/again")
    async def again(ident: int, request: Retry):
        try:
            jobs.retry(ident, request.runs, again=True)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return True

    @app.post("/api/jobs/{ident}/retry")
    async def retry(ident: int, request: Retry):
        try:
            jobs.retry(ident, request.runs, request.resume)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        return True

    @app.post("/api/jobs")
    async def create(job: Job):
        try:
            return jobs.create(job)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/jobs/{ident}/cancel")
    async def cancel(ident: int):
        try:
            await jobs.cancel(ident)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        return True

    @app.get("/api/deliveries")
    async def deliveries(after: int):
        return db.rows(
            "SELECT id,sid,content FROM activity_items WHERE id>? ORDER BY id LIMIT 50",
            after,
        )

    @app.get("/api/servers")
    async def servers():
        return [
            dict(endpoint=r["endpoint"], ok=r["ok"], tools=json.loads(r["schema"]))
            for r in db.rows("SELECT * FROM servers")
        ]

    @app.post("/api/servers")
    async def register(s: Server):
        if db.clean(s.endpoint) != s.endpoint:
            raise HTTPException(400, "请移除敏感信息")
        if s.remove:
            db.db.execute("DELETE FROM servers WHERE endpoint=?", (s.endpoint,))
            db.audit(None, "MCP " + s.endpoint, "移除")
        else:
            try:
                await connectors.check(db, s.endpoint)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        return await servers()

    @app.get("/api/recall/status")
    async def recall_status():
        from recall import health
        return health(db)

    @app.post("/api/recall")
    async def recall(q: Query):
        from memory import personal

        if personal.personal_search(q.query):
            return personal.search_hits(db, q.query, 8)
        await index.drain(db)
        if q.local_only:
            from recall import retrieve
            return await retrieve(db, q.query, 8, local_only=True)
        from identity import UserProfile
        profile=UserProfile(db)
        address=profile.current.address
        if address and (q.query.strip().casefold() == address.casefold() or q.query.strip() in ('称呼','我的称呼')):
            return [dict(source='用户设置',text=profile.describe(),date='已确认',profile=True)]
        from memory import summaries
        hits = await ranked_search(db, q.query)
        return (summaries.search(db, q.query) + hits)[:8]

    @app.post("/api/exclude")
    async def exclude(item: Exclude):
        from memory.forget import exclude_source
        from core import experience

        await index.drain(db)
        index.files(db)
        with db.db as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM recall_docs WHERE digest=?", (item.digest,)).fetchone()
            doc = index.resolve(db, row, {}) if row else None
            if doc:
                message = conn.execute("SELECT sid FROM messages WHERE id=?", (row["mid"],)).fetchone()
                exclude_source(db, item.digest, mid=row["mid"], sid=message[0] if message else None,
                               file=row["file"], body=doc["text"])
            elif not conn.execute("SELECT 1 FROM excluded WHERE digest=?", (item.digest,)).fetchone():
                raise HTTPException(409, "来源已变化，请重新检索")
            experience.invalidate(db)
        db.audit(None, "记忆检索", "排除来源")
        return True
