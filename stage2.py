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
        signals_task=asyncio.create_task(improvement_signals.maintain(jobs.store,log))
        recovery_task = asyncio.create_task(recovery.maintain(app, jobs.store, log))
        task = asyncio.create_task(runtime.supervise(app, jobs, log))
        app.state.scheduler = task
        extraction=asyncio.create_task(candidates.maintain(jobs.store))
        proactive_task = asyncio.create_task(proactive.maintain(app, jobs))
        news_task = asyncio.create_task(app.state.news_watch.maintain())
        indexing = asyncio.create_task(index.maintain(jobs.store))
        vector_worker = asyncio.create_task(embeddings.maintain(jobs.store))
        embedding = asyncio.create_task(semantic.maintain(jobs.store))
        discovery = getattr(app.state, "discovery", None)
        discovery_task = (
            asyncio.create_task(discovery.scheduler()) if discovery else None
        )
        try:
            yield
        finally:
            signals_task.cancel()
            await asyncio.gather(signals_task,return_exceptions=True)
            recovery_task.cancel()
            await asyncio.gather(recovery_task, return_exceptions=True)
            task.cancel()
            proactive_task.cancel()
            news_task.cancel()
            extraction.cancel()
            indexing.cancel()
            embedding.cancel()
            vector_worker.cancel()
            await asyncio.gather(task, proactive_task, news_task, extraction, indexing, embedding, vector_worker, return_exceptions=True)
            if discovery_task:
                discovery_task.cancel()
                await asyncio.gather(discovery_task, return_exceptions=True)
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
            "SELECT id,sid,kind,text,provider,due,cron,quiet,status,result,runs FROM jobs ORDER BY id DESC"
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
        from recall import signature

        row = db.db.execute(
            "SELECT * FROM recall_docs WHERE digest=? AND file IS NOT NULL",
            (item.digest,),
        ).fetchone()
        if row and (doc := index.resolve(db, row, {})):
            # 即使尚未建成锚点，按文件与正文的排除也应跨行号变化保留。
            db.db.execute(
                "INSERT OR IGNORE INTO excluded VALUES(?)",
                (signature(row["file"], doc["text"]),),
            )
        db.db.execute("INSERT OR IGNORE INTO excluded VALUES(?)", (item.digest,))
        from core import experience

        experience.invalidate(db)
        db.audit(None, "记忆检索", "排除来源")
        return True
