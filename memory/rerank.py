"""独立精排接口。只接受候选下标和分值，不使用服务返回的文档正文。"""

import asyncio
import math

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

import budget

from memory import service_profiles
from memory.service_profiles import (
    Profile as Profile,
    binding as binding,
    profiles as profiles,
    save as save,
    config as config,
)


class Probe(BaseModel):
    provider: str = Field(pattern=r"^(?:openai|(?:profile|rerank):[1-9][0-9]{0,17})$")
    revision: str


def endpoint(base: str) -> str:
    base = base.rstrip("/")
    return base if base.endswith("/rerank") else base + "/rerank"


def order(payload: dict, count: int, top: int) -> list[int]:
    if not isinstance(payload, dict):
        raise ValueError("无效的重排响应")
    results = payload.get("results", payload.get("data"))
    if not isinstance(results, list) or not top <= len(results) <= count:
        raise ValueError("候选数量不符")
    scores = {}
    for item in results:
        if not isinstance(item, dict):
            raise ValueError("无效候选")
        i = item.get("index")
        score = item.get("relevance_score", item.get("score"))
        if (
            not isinstance(i, int)
            or isinstance(i, bool)
            or not 0 <= i < count
            or i in scores
            or type(score) not in (int, float)
            or not math.isfinite(score)
        ):
            raise ValueError("无效的重排下标或分值")
        scores[i] = score
    return sorted(scores, key=scores.get, reverse=True)[:top]


async def request(store, provider: str, query: str, documents: list[str]) -> list[int]:
    model = config(store, provider)
    top = min(5, len(documents))
    body = dict(model=model["model"], query=query, documents=documents, top_n=top)
    headers = {"Authorization": "Bearer " + model["secret"]} if model["secret"] else {}
    url = endpoint(model["base_url"])
    async with httpx.AsyncClient(
        timeout=6, trust_env=url.startswith("https:")
    ) as client:
        reservation = budget.Reservation(store, provider, {**body, "max_tokens": 0})
        response = await client.post(url, json=body, headers=headers)
        response.raise_for_status()
        data = response.json()
        indices = order(data, len(documents), top)
        reservation.settle(data.get("usage"))
        return indices


def routes(app, store):
    from core import model_roles, capabilities

    @app.post("/api/rerank/models")
    async def update(req: Profile):
        return dict(id=save(store, req))

    @app.post("/api/rerank/models/{ident}/delete")
    async def delete(ident: int):
        return service_profiles.delete(store, ident, "rerank")

    @app.post("/api/rerank/probe")
    async def probe(req: Probe):
        if req.revision != model_roles.settings(store)["revision"]:
            raise HTTPException(409, "模型已变化，请刷新后测试")
        try:
            with capabilities.checking(store, req.provider, "rerank") as check:
                await asyncio.wait_for(
                    request(
                        store,
                        req.provider,
                        "哪种水果是黄色的？",
                        ["香蕉成熟后通常为黄色。", "天空是蓝色的。"],
                    ),
                    7,
                )
                check["detail"] = "精排格式"
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                502,
                f"重排服务返回 HTTP {exc.response.status_code}，请检查地址、密钥和模型名",
            ) from None
        except (ValueError, OverflowError, httpx.HTTPError, asyncio.TimeoutError):
            raise HTTPException(
                502, "重排测试失败，请检查连接、预算及返回的 index 和 relevance_score"
            ) from None
        return dict(ok=True)
