"""流式模型协议和单次请求的计量。中断时保留未结算预留。"""

import asyncio
import json

import httpx

import budget


def connection_error(exc, provider):
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        hint = {
            401: "鉴权失败，请检查密钥与服务地址是否匹配",
            403: "鉴权或权限不足，请检查模型权限或服务地区限制",
            404: "请检查 Base URL 和模型名称",
            429: "限流或额度不足，请检查余额或请求频率",
            400: "请检查模型名称与工具调用支持",
        }.get(code, "请检查服务状态")
        return f"HTTP {code}，{hint}"
    if isinstance(exc, httpx.ReadTimeout):
        return "网络超时，连续 75 秒未收到模型服务数据，请稍后重试"
    if isinstance(exc, httpx.ProxyError):
        return "网络代理连接失败，请检查 HTTPS_PROXY"
    hint = (
        "请检查服务地址、网络和 HTTPS_PROXY"
        if provider == "openai"
        else "请检查本机 Ollama 服务和 11434 端口"
    )
    return (
        ("网络连接超时" if isinstance(exc, httpx.ConnectTimeout) else "网络连接失败")
        + "，"
        + hint
    )


class ModelGateway:
    async def stream(
        self,
        store,
        provider,
        messages,
        tools=(),
        *,
        probe=False,
        retry=True,
        guard=None,
        response_format=None,
        max_tokens=2048,
    ):
        config = store.model_config(provider)
        kind = config["kind"]
        name = config["model"]
        endpoint = "http://127.0.0.1:11434/v1/chat/completions"
        headers = {}
        if kind == "openai":
            if not config["secret"]:
                raise ValueError("请在模型设置中保存 OpenAI 密钥")
            endpoint = config["base_url"] + "/chat/completions"
            headers["Authorization"] = "Bearer " + config["secret"]
        body = dict(
            model=name,
            messages=messages,
            stream=True,
            max_tokens=32 if probe else max_tokens,
        )
        if response_format:
            body["response_format"] = response_format
        if tools:
            body["tools"] = tools
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(75, connect=10),
            trust_env=kind == "openai",
        ) as client:
            for attempt in range(2):
                if guard:
                    guard(body)
                reservation = budget.Reservation(store, provider, body)
                started = False
                calls = {}
                try:
                    async with client.stream(
                        "POST", endpoint, headers=headers, json=body
                    ) as response:
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            chunk = line[5:].strip()
                            if chunk == "[DONE]":
                                for call in calls.values():
                                    yield "call", call
                                return
                            data = json.loads(chunk)
                            if budget.pi_tokens(data.get("usage")):
                                reservation.settle(data["usage"])
                                started = True
                                yield "usage", data["usage"]
                            if "error" in data:
                                error = data["error"]
                                if isinstance(error, dict):
                                    code = str(error.get("code") or error.get("type"))
                                    if code in (
                                        "401",
                                        "403",
                                        "invalid_api_key",
                                        "authentication_error",
                                    ):
                                        raise ValueError(
                                            "鉴权失败，请检查密钥与模型权限"
                                        )
                                    if code in (
                                        "429",
                                        "rate_limit_exceeded",
                                        "insufficient_quota",
                                    ):
                                        raise ValueError(
                                            "限流或额度不足，请稍后重试或检查余额"
                                        )
                                raise ValueError(
                                    "模型返回错误，请检查模型名称与工具支持"
                                )
                            if not data.get("choices"):
                                continue
                            choice = data["choices"][0]
                            delta = choice.get("delta") or {}
                            if delta.get("content"):
                                started = True
                                yield "text", delta["content"]
                            if choice.get("finish_reason") == "length" and not probe:
                                raise ValueError("已达模型单次输出长度限制")
                            for item in delta.get("tool_calls", []):
                                started = True
                                call = calls.setdefault(
                                    item["index"],
                                    dict(
                                        id="",
                                        type="function",
                                        function=dict(name="", arguments=""),
                                    ),
                                )
                                call["id"] = item.get("id") or call["id"]
                                for k in ("name", "arguments"):
                                    call["function"][k] += (
                                        item.get("function") or {}
                                    ).get(k) or ""
                        raise ValueError("网络中断，模型输出流提前断开，请重新发送")
                except httpx.HTTPError as exc:
                    code = (
                        exc.response.status_code
                        if isinstance(exc, httpx.HTTPStatusError)
                        else None
                    )
                    if (
                        not retry
                        or started
                        or attempt
                        or isinstance(exc, httpx.ReadTimeout)
                        or (code and code < 500 and code != 429)
                    ):
                        raise ValueError(
                            f"{store.provider_label(provider)} {connection_error(exc, kind)}"
                        ) from exc
                    yield "state", "连接异常，重试中"
                    await asyncio.sleep(0.5)
