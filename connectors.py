import asyncio
import json
import os
import re
import sys
from contextlib import AsyncExitStack

import httpx2
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

TIME = "stdio:time"


def check_endpoint(endpoint):
    if endpoint == TIME:
        return
    if (
        not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}/[\w/-]+", endpoint)
        or not 1024 <= int(endpoint.split(":")[2].split("/")[0]) <= 65535
    ):
        raise ValueError("仅支持内置时间服务或本机 HTTP MCP 地址")


def sandbox():
    # 只挂载运行库和固定版本的虚拟环境，不挂载用户目录或项目数据。
    args = [
        "--unshare-all",
        "--die-with-parent",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/bin",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--ro-bind",
        sys.prefix,
        "/venv",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/tmp",
        "/venv/bin/python",
        "-I",
        "-B",
        "-c",
        "from mcp_server_time import main; main()",
        "--local-timezone",
        "Asia/Shanghai",
    ]
    return StdioServerParameters(command="/usr/bin/bwrap", args=args)


async def exchange(endpoint, name=None, args=None):
    check_endpoint(endpoint)
    async with AsyncExitStack() as stack:
        if endpoint == TIME:
            transport = stdio_client(
                sandbox(), errlog=stack.enter_context(open(os.devnull, "w"))
            )
        else:
            client = await stack.enter_async_context(
                httpx2.AsyncClient(trust_env=False, timeout=6, follow_redirects=False)
            )
            transport = streamable_http_client(endpoint, http_client=client)
        read, write, *_ = await stack.enter_async_context(transport)
        session = await stack.enter_async_context(
            ClientSession(read, write, read_timeout_seconds=6)
        )
        await session.initialize()
        if name is None:
            return {
                t.name: t.input_schema
                for t in (await session.list_tools()).tools[:40]
                if re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", t.name)
            }
        reply = await session.call_tool(name, args)
        if reply.is_error:
            raise ValueError("MCP 工具返回错误")
        return (
            "\n".join(c.text for c in reply.content if c.type == "text")[:5000]
            or "无文本结果"
        )


async def check(store, endpoint):
    check_endpoint(endpoint)
    try:
        tools = await asyncio.wait_for(exchange(endpoint), 10)
        schema = store.clean(json.dumps(tools, ensure_ascii=False))
        if len(schema) > 64000:
            raise ValueError()
        json.loads(schema)
        ok = True
    except Exception:
        schema, ok = "{}", False
    store.db.execute(
        "INSERT OR REPLACE INTO servers(endpoint,schema,ok) VALUES(?,?,?)",
        (endpoint, schema, ok),
    )
    store.audit(None, "MCP " + endpoint, "已连接" if ok else "连接失败")
    return ok


def validate_call(store, endpoint, name, arguments):
    rows = store.rows("SELECT schema FROM servers WHERE endpoint=? AND ok=1", endpoint)
    if not rows or name not in json.loads(rows[0]["schema"]):
        raise ValueError("请在工具中心检查 MCP 连接与工具名")
    if not isinstance(json.loads(arguments), dict):
        raise ValueError("MCP 参数需为 JSON 对象")


async def call(store, endpoint, name, arguments):
    validate_call(store, endpoint, name, arguments)
    try:
        return await asyncio.wait_for(
            exchange(endpoint, name, json.loads(arguments)), 10
        )
    except Exception as e:
        store.db.execute("UPDATE servers SET ok=0 WHERE endpoint=?", (endpoint,))
        raise ValueError("MCP 调用失败或超时，请检查参数与服务状态") from e
