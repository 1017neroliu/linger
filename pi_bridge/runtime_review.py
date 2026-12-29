"""在独立网络和临时资料库启动真实 FastAPI，通过私有 Unix 套接字验收。"""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
import shutil
import tempfile
import time

import httpx
from playwright.async_api import async_playwright


# 只在临时命名空间内注入固定服务响应，不修改候选源码和用户配置。
BOOT = """
import asyncio, agent, uvicorn
from datetime import date
from app import create_app
app=create_app()
store=app.state.discovery.store
store.db.execute("UPDATE discovery_config SET provider='duckduckgo',enabled=1,daily_searches=0")
store.db.execute("INSERT OR REPLACE INTO discovery_state VALUES('content_mode','mixed')")
store.db.execute("INSERT INTO discovery_cards(day,kind,topic,title,summary,url,interest,sources,reason,reason_quote) VALUES(?,'dynamic','样例','运行态样例','合成摘要','https://example.org/demo',0,'[]','合成来源','')",(str(date.today()),))
for i in range(3):
    store.audit(None,'请求 '+str(i).zfill(12)+' · 接口','/api/demo · HTTP 500 · 10 ms')
failed=False
async def fixture(store,provider,messages,allow,**kwargs):
    global failed
    if allow and kwargs: raise ValueError('隔离检查不允许子任务工具')
    if kwargs:
        if not failed:
            failed=True
            raise asyncio.TimeoutError()
        yield 'text','模拟材料'
    else:
        yield 'text','模拟复核'
        await asyncio.sleep(.05)
        yield 'text','交付完成'
agent.model=fixture
uvicorn.run(app,uds='/bridge/api.sock',access_log=False,log_level='error')
"""


def add_assets(folder, root):
    # 快照不含位图和第三方库，只补齐前端运行所需的静态资源。
    web = root / "web"
    for source in web.rglob("*"):
        rel = source.relative_to(web)
        if source.is_symlink() or source.resolve() != source or not source.is_file():
            continue
        if (
            source.suffix
            not in {".png", ".jpg", ".webp", ".svg", ".woff", ".woff2", ".ttf"}
            and rel.parts[0] != "vendor"
        ):
            continue
        dest = folder / "web" / rel
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)


async def relay(reader, writer, path):
    async def pump(source, target):
        while block := await source.read(65536):
            target.write(block)
            await target.drain()
        if target.can_write_eof():
            target.write_eof()

    peer = None
    try:
        upstream, peer = await asyncio.open_unix_connection(path)
        await asyncio.gather(pump(reader, peer), pump(upstream, writer))
    except OSError:
        pass
    finally:
        writer.close()
        if peer:
            peer.close()


async def stop(proc):
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


async def healthy(path):
    transport = httpx.AsyncHTTPTransport(uds=str(path))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://localhost",
        headers={"X-Linger": "1"},
        timeout=3,
        trust_env=False,
    ) as client:
        response = await client.get("/api/health")
        state = response.raise_for_status().json()
        if not state.get("database") or not state.get("scheduler"):
            raise ValueError("数据库或调度器未就绪")
        return state


async def ready(proc, path, timeout=20):
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        if proc.returncode is not None:
            raise ValueError(f"实例在启动时退出，退出码 {proc.returncode}")
        try:
            await healthy(path)
            return round(time.monotonic() - started, 2)
        except (httpx.HTTPError, ValueError, OSError):
            await asyncio.sleep(0.15)
    raise ValueError("独立实例启动超时")


@asynccontextmanager
async def isolated(folder):
    with tempfile.TemporaryDirectory(prefix="linger-qa-") as bridge:
        path = Path(bridge) / "api.sock"
        env = Path(sys.prefix)
        cmd = [
            "/usr/bin/bwrap",
            "--die-with-parent",
            "--unshare-all",
            "--new-session",
            "--clearenv",
            "--setenv",
            "HOME",
            "/tmp",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "LINGER_DATA",
            "/tmp/private",
            "--setenv",
            "LINGER_PI_PROJECTS",
            "",
            "--setenv",
            "PYTHONDONTWRITEBYTECODE",
            "1",
            "--setenv",
            "OPENBLAS_NUM_THREADS",
            "1",
        ]
        for name in ["/usr", "/lib", "/lib64", "/bin"]:
            if Path(name).exists():
                cmd.extend(["--ro-bind", name, name])
        cmd += [
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--bind",
            bridge,
            "/bridge",
            "--ro-bind",
            str(folder),
            "/project",
            "--ro-bind",
            str(env / "lib"),
            "/venv/lib",
            "--ro-bind",
            str(env / "pyvenv.cfg"),
            "/venv/pyvenv.cfg",
            "--symlink",
            "/usr/bin",
            "/venv/bin",
            "--chdir",
            "/project",
            "/usr/bin/prlimit",
            "--cpu=60",
            "--as=2147483648",
            "--fsize=16777216",
            "--",
            "/venv/bin/python3",
            "-c",
            BOOT,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            env={"PATH": "/usr/bin:/bin"},
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            startup = await ready(proc, path)
            server = await asyncio.start_server(
                lambda r, w: relay(r, w, path), "127.0.0.1", 0
            )
            async with server:
                port = server.sockets[0].getsockname()[1]
                yield f"http://127.0.0.1:{port}", startup
                await healthy(path)
        finally:
            await stop(proc)


async def interact(origin, out=None):
    errors = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome")
        try:
            page = await browser.new_page(
                viewport=dict(width=1360, height=900), service_workers="block"
            )
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: errors.append(type(e).__name__))
            page.on(
                "response",
                lambda r: errors.append(r.status) if r.status >= 500 else None,
            )
            page.on(
                "console",
                lambda m: errors.append("console") if m.type == "error" else None,
            )

            async def socket_route(ws):
                if ws.url.startswith(origin.replace("http://", "ws://") + "/"):
                    ws.connect_to_server()
                else:
                    await ws.close()

            await page.route_web_socket("**/*", socket_route)
            await page.route(
                "**/*",
                lambda r: r.continue_()
                if r.request.url.startswith(origin + "/")
                else r.abort(),
            )
            await page.goto(origin)
            await page.wait_for_selector("#examples button")
            await page.select_option("#provider", "offline")

            async def send(text, approve=None):
                await page.fill("#chat textarea", text)
                await page.click("#send")
                if approve is not None:
                    await page.click(
                        "#approval .primary"
                        if approve
                        else "#approval button:not(.primary)"
                    )
                await page.wait_for_function("()=>!controller")
                if await page.input_value("#chat textarea"):
                    raise ValueError("发送后输入未清空")

            await send("以后叫我 星舟", True)
            await page.click("#new")
            await send("我的称呼是什么？")
            await page.locator("#log .assistant", has_text="星舟").last.wait_for()
            await page.reload()
            await page.wait_for_selector("#log .assistant")
            await page.evaluate("personal()")
            if await page.input_value("#identityForm [name=address]") != "星舟":
                raise ValueError("刷新后称呼不同步")
            await page.wait_for_function(
                """()=>{const url=document.querySelector('#topPortrait').src;return !!url && ['.currentPortrait','#orb img','#face img'].every(s=>document.querySelector(s)?.src===url) && getComputedStyle(document.querySelector('#log .assistant'),'::before').backgroundImage.includes(url)}"""
            )
            await page.click("#close")
            await send("/读取 sample.md", False)
            await page.locator("#log .notice", has_text="拒绝").last.wait_for()
            await send("/读取 sample.md", True)
            await page.locator("#log .assistant", has_text="不存在").last.wait_for()
            await send("/命令 rm")
            await page.locator("#log .dismissFailure").last.click()
            await page.wait_for_selector("#log .closedFailure")
            await page.click("#inbox")
            await page.wait_for_selector("#inboxView .discoveryBlock")
            sample = page.locator("#inboxView .discoveryCard", has_text="运行态样例")
            await sample.get_by_text("收藏", exact=True).click()
            await sample.get_by_text("取消收藏", exact=True).wait_for()
            await page.click("#new")
            await page.select_option("#provider", "ollama")
            await send("模拟流式回答")
            await page.locator(
                "#log .assistant", has_text="模拟复核交付完成"
            ).wait_for()
            await page.fill("#chat textarea", "后台分析，不联网，分别评估：成本、风险")
            await page.click("#send")
            await page.check("#approval [name=unattended]")
            await page.click("#approval .primary")
            await page.wait_for_function("()=>!controller")
            for _ in range(80):
                rows = await page.evaluate("api('executions')")
                if (
                    rows
                    and rows[0]["state"] == "已完成"
                    and rows[0]["recovery"]["attempts"] == 2
                ):
                    break
                await asyncio.sleep(0.2)
            else:
                raise ValueError("后台任务没有从中断中恢复")
            await page.reload()
            await page.locator("#log .delivery", has_text="模拟复核交付完成").wait_for()
            await page.evaluate("recoveryDesk()")
            await page.get_by_text("核对改进任务", exact=True).first.wait_for()
            if out:
                await page.screenshot(path=out / "proposals.png")
            await page.click("#close")
            for i in range(3):
                await page.click("#new")
                await page.select_option("#provider", "offline")
                await send("/临时工具 去重、排序\n乙\n甲\n乙")
            await page.evaluate("experienceDesk()")
            await page.get_by_text("建议保存为技能", exact=True).wait_for()
            if out:
                await page.screenshot(path=out / "recommendation.png")
            await page.fill("article [name=recipeName]", "测试整理")
            await page.get_by_text("保存并启用", exact=True).click()
            await page.click("#dangerAccept")
            await page.wait_for_function(
                "()=>!document.querySelector('article [name=recipeName]')"
            )
            if not await page.evaluate(
                "async()=> (await api('extensions')).skills.some(r=>r.name==='测试整理')"
            ):
                raise ValueError("技能未成功保存")
            await page.click("#close")
            await page.click("#new")
            await page.select_option("#provider", "offline")
            await send("/时间")
            await page.wait_for_selector("#log .assistant")
            for width in [1360, 390]:
                await page.set_viewport_size(dict(width=width, height=850))
                await page.fill("#chat textarea", "交互检查")
                await page.locator("#send").click(trial=True)
                if not await page.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth+1"
                ):
                    raise ValueError("运行态页面横向溢出")
                if out:
                    await page.screenshot(path=out / f"runtime-{width}.png")
            if errors:
                raise ValueError("页面出现异常：" + str(errors[:4]))
        finally:
            await browser.close()


async def verify(folder, out=None):
    try:
        async with isolated(folder) as (url, startup):
            await asyncio.wait_for(interact(url, out), 60)
            return dict(
                启动秒=startup,
                健康="数据库和调度器通过",
                交互="流式对话、称呼、头像、文件审批、错误关闭、动态收藏、后台恢复、改进与技能建议、桌面和手机通过",
            )
    except Exception as exc:
        raise ValueError(
            "运行态验收失败："
            + (str(exc)[:130] if isinstance(exc, ValueError) else type(exc).__name__)
        ) from exc
