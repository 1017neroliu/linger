import asyncio
import json

import httpx
import pytest

import agent
from storage import Store


@pytest.fixture
def replay(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.configure("openai", "fixture", "fixture", "http://127.0.0.1/v1")
    requests = []
    streams = []

    def serve(request):
        requests.append(json.loads(request.content))
        items = streams.pop(0)
        if isinstance(items, int):
            return httpx.Response(items)
        return httpx.Response(
            200,
            text="".join(
                "data: "
                + (item if isinstance(item, str) else json.dumps(item))
                + "\n\n"
                for item in items
            ),
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(serve), **kw),
    )
    yield store, requests, streams
    store.db.close()


def delta(**delta):
    return dict(choices=[dict(delta=delta)])


async def collect(source):
    return [event async for event in source]


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_model_replay(replay, provider):
    store, requests, streams = replay
    streams.append(
        [
            delta(content="一"),
            delta(content="二"),
            delta(
                tool_calls=[
                    dict(index=0, id="a", function=dict(name="ti", arguments="{"))
                ]
            ),
            delta(tool_calls=[dict(index=0, function=dict(name="me", arguments="}"))]),
            dict(usage=dict(total_tokens=17)),
            "[DONE]",
        ]
    )
    result = asyncio.run(collect(agent.model(store, provider, [], {"time"})))
    assert result == [
        ("text", "一"),
        ("text", "二"),
        (
            "call",
            dict(id="a", type="function", function=dict(name="time", arguments="{}")),
        ),
    ]
    assert [t["function"]["name"] for t in requests[0]["tools"]] == ["time"]
    assert store.rows("select tokens,estimated from usage") == [
        dict(tokens=17, estimated=0)
    ]


def test_retry_and_truncation(replay):
    store, requests, streams = replay
    streams.extend([503, [delta(content="partial")]])
    with pytest.raises(ValueError, match="网络中断"):
        asyncio.run(
            collect(
                agent.model(
                    store,
                    "ollama",
                    [],
                    False,
                    probe=True,
                    response_format={"type": "json_object"},
                )
            )
        )
    assert requests[0] == requests[1]
    assert (
        requests[0]["max_tokens"] == 32
        and requests[0]["response_format"]["type"] == "json_object"
    )
    assert len(store.rows("select * from usage where estimated=1")) == 2


def test_cancel(replay):
    store, requests, streams = replay
    streams.append(
        [delta(content="partial"), dict(usage=dict(total_tokens=17)), "[DONE]"]
    )

    async def cancel():
        stream = agent.model(store, "ollama", [], False)
        assert await anext(stream) == ("text", "partial")
        with pytest.raises(asyncio.CancelledError):
            await stream.athrow(asyncio.CancelledError())

    asyncio.run(cancel())
    assert len(requests) == 1 and store.rows("select estimated from usage") == [
        dict(estimated=1)
    ]


def test_gateway_usage(replay):
    from core.model_gateway import ModelGateway

    store, requests, streams = replay
    streams.append([dict(usage=dict(total_tokens=17)), "[DONE]"])
    assert asyncio.run(collect(ModelGateway().stream(store, "ollama", []))) == [
        ("usage", {"total_tokens": 17})
    ]


def test_no_retry_after_tool_delta(replay):
    store, requests, streams = replay
    streams.append(
        [
            delta(
                tool_calls=[
                    dict(index=0, id="call", function=dict(name="time", arguments="{"))
                ]
            )
        ]
    )
    with pytest.raises(ValueError, match="网络中断"):
        asyncio.run(collect(agent.model(store, "openai", [], {"time"})))
    assert len(requests) == 1


def test_auth_and_limit(replay):
    store, requests, streams = replay
    streams.append(401)
    with pytest.raises(ValueError, match="鉴权失败"):
        asyncio.run(collect(agent.model(store, "openai", [], False)))
    store.db.execute("update limits_config set daily=1")
    with pytest.raises(ValueError, match="预算不足"):
        asyncio.run(collect(agent.model(store, "openai", [], False)))
    assert len(requests) == 1
