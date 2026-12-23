"""只登记用户主动发起的协议测试，结果绑定调用前的实际目标。"""

import json
import time
from contextlib import contextmanager
from fastapi import HTTPException
from memory import service_profiles
from core import model_roles

SCHEMA = """CREATE TABLE IF NOT EXISTS capability_checks(
 provider TEXT, capability TEXT, target TEXT, stamp REAL, passed INTEGER, detail TEXT,
 PRIMARY KEY(provider,capability));"""


def target(store, provider):
    if provider.startswith(("embedding:", "rerank:")):
        return service_profiles.binding(store, provider, provider.split(":")[0])
    if store.provider_kind(provider) in ("ollama", "openai"):
        return model_roles.target(store, provider)
    return ""


@contextmanager
def checking(store, provider, capability):
    before = target(store, provider)
    if not before:
        raise HTTPException(400, "测试档案不可用")
    result = {}
    passed = False
    try:
        yield result
        passed = True
    finally:
        if before != target(store, provider):
            raise HTTPException(409, "测试期间模型已改变，结果已丢弃")
        store.db.execute(
            "INSERT OR REPLACE INTO capability_checks VALUES(?,?,?,?,?,?)",
            (
                provider,
                capability,
                before,
                time.time(),
                int(passed),
                result.get("detail", "") if passed else "",
            ),
        )


def listing(store):
    return [
        dict(
            provider=r["provider"],
            capability=r["capability"],
            stamp=r["stamp"],
            passed=bool(r["passed"]),
            detail=r["detail"],
        )
        for r in store.rows("SELECT * FROM capability_checks ORDER BY stamp DESC")
        if target(store, r["provider"]) == r["target"]
    ]


async def probe(store, provider, kind):
    import agent

    text = "只回复 OK"
    kwargs = {"probe": True}
    allow = False
    if kind == "tools":
        text = "仅提出一次 time 工具调用，参数为空对象。不要回答正文。"
        allow = {"time"}
    elif kind == "schema":
        text = "仅输出 JSON 对象，ok 为布尔值 true。"
        kwargs["response_format"] = dict(
            type="json_schema",
            json_schema=dict(
                name="probe",
                strict=True,
                schema=dict(
                    type="object",
                    properties=dict(ok=dict(type="boolean")),
                    required=["ok"],
                    additionalProperties=False,
                ),
            ),
        )
    body = ""
    calls = []
    async for event, value in agent.model(
        store, provider, [dict(role="user", content=text)], allow, **kwargs
    ):
        if event == "text":
            body += value
        if event == "call":
            calls.append(value["function"])
    if kind == "tools":
        if (
            len(calls) != 1
            or calls[0]["name"] != "time"
            or json.loads(calls[0]["arguments"]) != {}
        ):
            raise ValueError("模型未返回预期的 time 调用")
    elif kind == "schema":
        payload = json.loads(body)
        if calls or payload != {"ok": True} or payload["ok"] is not True:
            raise ValueError("模型返回的 JSON 不符合结构")
    elif not body.strip():
        raise ValueError("模型没有返回正文，请检查模型名和流式接口")
