"""历史造型读取、图片任务与终态通知。"""

import asyncio
import time
import json
from pathlib import Path
import re
from uuid import uuid4
from typing import Literal

from fastapi import HTTPException

from pydantic import BaseModel, Field, ConfigDict
import workers_images as images
from storage import atomic

FIELDS = json.loads(Path(__file__).with_name("character.json").read_text())
DEFAULT = {k: f["default"] for k, f in FIELDS.items()}


def normalize(values, partial=False):
    result = {} if partial else DEFAULT.copy()
    warnings = []
    if not isinstance(values, dict):
        raise ValueError("需要形象参数对象")
    for name, v in values.items():
        if name not in FIELDS:
            warnings.append("忽略未知字段")
            continue
        if partial and v is None:
            continue
        f = FIELDS[name]
        valid = isinstance(v, type(f["default"])) and not isinstance(v, bool)
        if valid and f.get("multi"):
            valid = (
                len(v) <= len(f["options"])
                and all(isinstance(x, str) and x in f["options"] for x in v)
                and len(v) == len(set(v))
            )
        elif valid and f.get("color"):
            valid = bool(re.fullmatch("#[a-fA-F0-9]{6}", v))
            v = v.lower()
        elif valid:
            valid = str(v) in f["options"]
        if not valid:
            warnings.append(f["label"] + "无效，已恢复默认值")
        result[name] = v if valid else f["default"]
    return result, warnings


def versions(store):
    path = store.memory / "character.json"
    if path.is_symlink():
        raise HTTPException(400, "形象历史文件不能是链接")
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or any(
            not re.fullmatch("c[0-9a-f]{16}", k) or not isinstance(v, dict)
            for k, v in data.items()
        ):
            raise ValueError
        return data
    except ValueError:
        raise HTTPException(
            409, "形象历史格式有误，请恢复 character.json 备份"
        ) from None


def persist(store, history):
    atomic(
        store.memory / "character.json",
        json.dumps(history, ensure_ascii=False, indent=2),
    )


TASK_LIMIT = 240


ImageService = Literal["cloudflare", "muse"]


class Settings(BaseModel):
    provider: ImageService = "cloudflare"
    model: Literal["klein", "schnell"] | None = None
    account: str = Field(default="", max_length=32)
    token: str = Field(default="", max_length=512)
    forget: bool = False


class TaskInput(BaseModel):
    provider: ImageService = "cloudflare"
    model_config = ConfigDict(extra="forbid")
    text: str = Field(default="", max_length=1200)
    avatar: str = Field(default="", max_length=40)
    candidate_task: str = Field(default="", max_length=32)
    index: int = Field(default=0, ge=0, le=3)
    retry_of: str = Field(default="", max_length=32)
    consent: bool = False
    review: bool = False


def pack(store, key):
    rows = store.rows("SELECT * FROM portrait_sets WHERE id=?", key)
    if not rows:
        return {}
    row = rows[0]
    for field in ["profile", "frames"]:
        row[field] = json.loads(row[field])
    return row


def insert_pack(store, frames, icon, profile, reference):
    key = "p" + uuid4().hex
    store.db.execute(
        "INSERT INTO portrait_sets VALUES(?,?,?,?,?)",
        (
            key,
            json.dumps(frames),
            icon,
            json.dumps(profile, ensure_ascii=False),
            reference,
        ),
    )
    return key


def routes(app, store, presence):
    running = app.state.design_tasks = {}
    db = store.db

    def log(key, phase, chars=0, code=""):
        db.execute(
            "INSERT INTO design_trace(task,ms,phase,chars,code) SELECT id,round((?-started)*1000),?,?,? FROM design_tasks WHERE id=?",
            (time.time(), store.clean(phase)[:200], chars, code, key),
        )

    def finish(key, status, detail, result=None):
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                "SELECT description,base FROM design_tasks WHERE id=? AND status IN ('queued','running')",
                (key,),
            ).fetchone()
            if row:
                detail = store.clean(detail)
                db.execute(
                    "UPDATE design_tasks SET status=?,detail=?,result=?,ended=? WHERE id=?",
                    (
                        status,
                        detail,
                        json.dumps(result, ensure_ascii=False) if result else "",
                        time.time(),
                        key,
                    ),
                )
                label = {
                    "done": "完成",
                    "error": "失败",
                    "cancelled": "已取消",
                    "timeout": "超时",
                }[status]
                if result and "frames" in result:
                    parent = json.loads(row[1])["avatar"]
                    current = pack(store, parent)
                    if not current:
                        raise images.ImageError("原形象已移除")
                    db.execute(
                        "UPDATE portrait_sets SET frames=? WHERE id=?",
                        (json.dumps({**current["frames"], **result["frames"]}), parent),
                    )
                    db.execute(
                        "UPDATE design_tasks SET result=? WHERE id=?",
                        (json.dumps({"updated": parent}), key),
                    )
                item = store.notify(
                    0,
                    "形象设计",
                    "形象设计" + label + " · " + (row[0] or "参考图"),
                    detail,
                )
                db.execute(
                    "INSERT INTO activity_links(item,design) VALUES(?,?)", (item, key)
                )
                log(key, label, 0, status)
                store.audit(None, "形象设计", label + " · " + key[:10])
            db.commit()
        except BaseException:
            db.rollback()
            raise

    for row in store.rows(
        "SELECT id FROM design_tasks WHERE status IN ('queued','running')"
    ):
        finish(row["id"], "error", "服务中断，原形象未变化，请重新提交。")

    @app.get("/api/character/settings")
    async def settings():
        return dict(
            account=store.image_account,
            model=store.image_model,
            provider=store.image_service,
            configured=store.image_configured,
            cloudflare_configured=bool(store.image_token),
            muse_configured=bool(store.muse_token),
            used=images.usage(store),
            limit=images.LIMIT,
        )

    @app.post("/api/character/settings")
    async def configure(req: Settings):
        if running:
            raise HTTPException(409, "请先结束当前图片任务")
        if req.provider == "muse":
            if req.forget:
                store.muse_key.unlink(missing_ok=True)
                store.muse_token = ""
            else:
                token = req.token.strip() or store.muse_token
                if (
                    not re.fullmatch(r"[!-~]{12,512}", token)
                    or req.account
                    or req.model
                ):
                    raise HTTPException(400, "请填写有效的 Meta Model API Key")
                if req.token.strip():
                    atomic(
                        store.muse_key, store.cipher.encrypt(token.encode()).decode()
                    )
                    store.muse_token = token
        elif req.forget:
            store.image_key.unlink(missing_ok=True)
            store.image_account = store.image_token = ""
            store.image_model = "klein"
        else:
            token = req.token.strip() or store.image_token
            if (
                not re.fullmatch("[0-9a-fA-F]{32}", req.account)
                or not re.fullmatch(r"[!-~]{12,512}", token)
                or (not req.token.strip() and req.account != store.image_account)
            ):
                raise HTTPException(400, "请输入 32 位 Account ID 和有效的 API Token")
            model = req.model or store.image_model
            if (req.account, token, model) != (
                store.image_account,
                store.image_token,
                store.image_model,
            ):
                saved = "\n".join((req.account, token, model))
                atomic(store.image_key, store.cipher.encrypt(saved.encode()).decode())
            store.image_account, store.image_token = req.account, token
            store.image_model = model
        if not req.forget and req.provider != store.image_service:
            atomic(store.provider_file, req.provider)
            store.image_service = req.provider
        store.audit(
            None,
            "Muse 生图设置" if req.provider == "muse" else "在线生图设置",
            "已清除" if req.forget else "已保存",
        )
        return await settings()

    async def work(key, plan):
        db.execute("UPDATE design_tasks SET status='running' WHERE id=?", (key,))
        poses = plan["kind"] == "poses"
        presence.update(key, "background" if poses else "thinking")
        outcome = "error"
        stage = "准备图片"

        def report(value):
            nonlocal stage
            stage = value
            log(key, value)
            db.execute("UPDATE design_tasks SET stage=? WHERE id=?", (value, key))

        try:
            base = pack(store, plan["avatar"])
            if plan.get("candidate_task"):
                parent = await read(plan["candidate_task"])
                result = parent["result"]
                base = dict(
                    profile=result["profile"],
                    reference=result["candidates"][plan["index"]]["reference"],
                )
            if (plan["avatar"] or plan.get("candidate_task")) and not base.get(
                "reference"
            ):
                raise images.ImageError("参考形象已移除，请重新选择")
            factory = (
                images.MuseImage
                if plan["provider"] == "muse"
                else app.state.image_provider
            )
            provider = factory(store, key, report)
            deadline = asyncio.get_running_loop().time() + TASK_LIMIT
            result = await asyncio.wait_for(
                images.generate(provider, plan, base, report, deadline=deadline),
                TASK_LIMIT,
            )
            finish(
                key,
                "done",
                "五张状态姿态已就绪" if poses else "候选已生成，请选择后确认应用",
                result,
            )
            outcome = "done"
        except asyncio.CancelledError:
            finish(key, "cancelled", "已取消图片任务，已经发送的请求可能计费。")
            outcome = "idle"
        except (asyncio.TimeoutError, TimeoutError):
            finish(
                key,
                "timeout",
                f"{stage}超时，已停止。单请求最长 65 秒，总时限 {TASK_LIMIT} 秒。",
            )
        except images.ImageError as exc:
            finish(key, "error", stage + " · " + str(exc))
        except Exception as exc:
            log(key, "未完成", 0, type(exc).__name__)
            finish(key, "error", stage + "未完成，请检查网络和模型服务。")
        finally:
            presence.update(key, outcome)

    app.state.image_provider = images.WorkersAI

    def enqueue(plan):
        if running:
            raise HTTPException(409, "已有图片任务，先查看进度或取消")
        plan.setdefault("provider", "cloudflare")
        if plan["provider"] != store.image_service:
            raise HTTPException(409, "生图服务已变化，请切回原服务后重试")
        if not store.image_configured:
            raise HTTPException(409, "请先配置当前生图服务的密钥")
        key = uuid4().hex
        db.execute(
            "INSERT INTO design_tasks VALUES(?,?,?,?,?,'排队中','queued','','',NULL)",
            (
                key,
                plan["text"],
                json.dumps(plan, ensure_ascii=False),
                bool(plan["avatar"] or plan.get("candidate_task")),
                time.time(),
            ),
        )
        log(key, "已排队", 0, plan["kind"])
        task = running[key] = asyncio.create_task(work(key, plan))
        task.add_done_callback(lambda _: running.pop(key, None))
        return key

    app.state.enqueue_images = enqueue

    @app.post("/api/character/tasks")
    async def submit(req: TaskInput):
        if not req.consent:
            raise HTTPException(403, "请确认发送描述和选中的主图，可能计费")
        if req.retry_of:
            row = await read(req.retry_of)
            if row["legacy"] or row["status"] not in ("cancelled", "error", "timeout"):
                raise HTTPException(409, "历史生成方式已停用，请使用在线生图")
            plan = json.loads(
                store.rows("SELECT base FROM design_tasks WHERE id=?", req.retry_of)[0][
                    "base"
                ]
            )
        else:
            from identity import read_profile

            if req.avatar and (
                req.avatar != read_profile(store).avatar or not pack(store, req.avatar)
            ):
                raise HTTPException(409, "当前主图已变化，请重新打开定制面板")
            plan = dict(
                kind="candidates",
                avatar=req.avatar,
                text=req.text.strip(),
                provider=req.provider,
                review=req.review and req.provider == "cloudflare",
            )
            if req.candidate_task:
                parent = await read(req.candidate_task)
                if (
                    req.avatar
                    or parent["provider"] != req.provider
                    or parent["status"] != "done"
                    or parent["kind"] != "candidates"
                    or req.index >= len(parent["result"]["candidates"])
                ):
                    raise HTTPException(409, "候选已失效，请重新选择")
                plan.update(candidate_task=req.candidate_task, index=req.index)
        if req.retry_of:
            plan["retry_of"] = req.retry_of
        if not plan["text"] or store.clean(plan["text"]) != plan["text"]:
            raise HTTPException(400, "请填写描述并移除敏感内容")
        return dict(id=enqueue(plan))

    @app.get("/api/character/current")
    async def current():
        return next(iter(running), None)

    @app.get("/api/character/latest")
    async def latest(poses_for: str = ""):
        if poses_for:
            rows = store.rows(
                "SELECT id,status FROM design_tasks WHERE json_extract(base,'$.kind')='poses' AND json_extract(base,'$.avatar')=? ORDER BY started DESC LIMIT 1",
                poses_for,
            )
            return rows[0] if rows else None
        rows = store.rows(
            "SELECT id,status FROM design_tasks WHERE json_extract(base,'$.kind') IN ('poses','candidates') AND coalesce(json_extract(base,'$.provider'),'cloudflare')=? ORDER BY started DESC LIMIT 1",
            store.image_service,
        )
        return rows[0] if rows else None

    @app.get("/api/character/tasks/{key}/trace")
    async def trace(key: str):
        return store.rows(
            "SELECT ms,phase,chars,code FROM design_trace WHERE task=? ORDER BY id", key
        )

    @app.get("/api/character/tasks/{key}")
    async def read(key: str):
        rows = store.rows("SELECT * FROM design_tasks WHERE id=?", key)
        if not rows:
            raise HTTPException(404, "找不到图片任务")
        row = rows[0]
        plan = json.loads(row.pop("base"))
        row["provider"] = plan.get("provider", "cloudflare")
        row["kind"] = plan.get("kind", "legacy")
        row["legacy"] = row["kind"] == "legacy"
        row["elapsed"] = int((row["ended"] or time.time()) - row["started"])
        row["result"] = json.loads(row["result"]) if row["result"] else None
        if row["legacy"] and row["result"]:
            import legacy_portrait

            try:
                row["result"] = {
                    "candidates": [
                        legacy_portrait.validate(x) for x in row["result"]["candidates"]
                    ]
                }
            except (ValueError, KeyError, TypeError):
                row["result"] = None
        return row

    @app.post("/api/character/tasks/{key}/cancel")
    async def cancel(key: str):
        task = running.get(key)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            finish(key, "cancelled", "设计已取消")
        return await read(key)

    @app.get("/api/character/pack/{key}")
    async def get_pack(key: str):
        if not (value := pack(store, key)):
            raise HTTPException(404, "未找到素材包")
        return value
