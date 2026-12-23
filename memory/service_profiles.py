"""向量和精排服务使用独立档案，地址与密钥处理规则一致。"""

import hashlib
import re
from pydantic import BaseModel, Field, HttpUrl
from fastapi import HTTPException

SCHEMA = """CREATE TABLE IF NOT EXISTS rerank_profiles(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, model TEXT NOT NULL,
 base_url TEXT NOT NULL, secret TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS embedding_profiles(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, model TEXT NOT NULL,
 base_url TEXT NOT NULL, secret TEXT NOT NULL);"""

TABLES = {"rerank": "rerank_profiles", "embedding": "embedding_profiles"}


class Profile(BaseModel):
    id: int | None = Field(None, ge=1, le=2**63 - 1)
    name: str = Field(min_length=1, max_length=40)
    model: str = Field(pattern=r"^[\w.:/-]{1,100}$")
    base_url: HttpUrl
    key: str | None = Field(None, max_length=512)


def profiles(store, kind="rerank") -> list[dict]:
    return store.rows(
        f"SELECT id,name,model,base_url,secret!='' AS has_key FROM {TABLES[kind]} ORDER BY id"
    )


def binding(store, provider: str, kind="rerank") -> str:
    if not re.fullmatch(kind + r":[1-9][0-9]{0,17}", provider):
        return ""
    row = store.db.execute(
        f"SELECT model,base_url,secret FROM {TABLES[kind]} WHERE id=?",
        (int(provider.split(":")[1]),),
    ).fetchone()
    return hashlib.sha256(repr(tuple(row)).encode()).hexdigest() if row else ""


def config(store, provider: str, kind="rerank") -> dict:
    if binding(store, provider, kind):
        row = store.rows(
            f"SELECT model,base_url,secret FROM {TABLES[kind]} WHERE id=?",
            int(provider.split(":")[1]),
        )[0]
        if row["secret"]:
            row["secret"] = store.cipher.decrypt(row["secret"].encode()).decode()
        return row
    if store.provider_kind(provider) == "openai":
        return store.model_config(provider)
    raise ValueError("检索模型档案不可用")


def save(store, req: Profile, kind="rerank") -> int:
    url = req.base_url
    base = str(url).rstrip("/")
    local = url.host in ("localhost", "127.0.0.1", "[::1]")
    if (
        (url.scheme != "https" and not local)
        or url.username
        or url.password
        or url.query is not None
        or url.fragment is not None
        or base.endswith(
            ("/chat/completions", "/embeddings" if kind == "rerank" else "/rerank")
        )
    ):
        raise HTTPException(
            400, "请填写 HTTPS Base URL 或完整接口地址，本机回环地址也支持 HTTP"
        )
    if not req.name.strip() or any(
        store.clean(v) != v or (req.key and req.key in v)
        for v in (base, req.name, req.model)
    ):
        raise HTTPException(400, "请核对名称和地址并移除敏感信息")
    if req.key and not re.fullmatch("[!-~]{10,512}", req.key):
        raise HTTPException(
            400, "密钥可留空，填写时请使用 10 至 512 位非空白 ASCII 字符"
        )
    existing = store.db.execute(
        f"SELECT base_url,secret FROM {TABLES[kind]} WHERE id=?", (req.id,)
    ).fetchone()
    if req.id and not existing:
        raise HTTPException(404, "检索模型档案已删除")
    secret = existing["secret"] if existing else ""
    if req.key is not None:
        secret = store.cipher.encrypt(req.key.encode()).decode() if req.key else ""
    elif secret and existing["base_url"] != base:
        raise HTTPException(400, "更换服务地址需要重新输入密钥或勾选删除密钥")
    fields = (req.name.strip(), req.model, base, secret)
    with store.db as db:
        db.execute("BEGIN IMMEDIATE")
        ident = req.id
        if ident:
            db.execute(
                f"UPDATE {TABLES[kind]} SET name=?,model=?,base_url=?,secret=? WHERE id=?",
                (*fields, ident),
            )
        else:
            ident = db.execute(
                f"INSERT INTO {TABLES[kind]}(name,model,base_url,secret) VALUES(?,?,?,?)",
                fields,
            ).lastrowid
        store.reload_profile_secrets()
        store.audit(None, "检索模型", "已保存档案")
    return ident


def delete(store, ident: int, kind: str):
    if not store.db.execute(
        f"DELETE FROM {TABLES[kind]} WHERE id=?", (ident,)
    ).rowcount:
        raise HTTPException(404, "检索模型档案不存在")
    store.reload_profile_secrets()
    store.audit(None, "检索模型", "已删除档案")
    return True
