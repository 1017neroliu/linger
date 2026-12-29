"""独立资料库与固定协议样例。每轮保留日期标记会话及脱敏页面截图。"""

import asyncio
from datetime import date
from pathlib import Path
import tempfile
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright

import agent
import budget
from app import create_app
from core import model_roles
from memory import index, service_profiles
from storage import Store


async def check(base):
    root = base / "private"
    folder = base / "资料 冬至"
    folder.mkdir()
    sample = folder / "note.md"
    sample.write_text("仅用于本地校验的星彩标记")
    missing = base / "kelvin_94-hollow"
    mixed = base / "ledger归档.md"
    mixed.write_text("混排文件名校验")
    application = create_app(root)
    store = application.state.discovery.store
    sid = store.db.execute(
        "INSERT INTO sessions(title) VALUES(?)",
        (f"[test] {date.today()} 阶段零目录清单及正文复核",),
    ).lastrowid
    for value in ["检查工具样例", "整理文档", "城市灯光", "雨季的数据"]:
        store.add(sid, "user", value)
    index.sync(store)
    ident = service_profiles.save(
        store,
        service_profiles.Profile(
            name="本机模拟", model="phase0", base_url="http://127.0.0.1:1/v1"
        ),
        "embedding",
    )
    original = model_roles.settings(store)
    model_roles.save(
        store,
        model_roles.Roles(
            main="session",
            embed=f"embedding:{ident}",
            mem="off",
            embed_consent=True,
            revision=original["revision"],
        ),
    )
    store.embedding_error = store.embedding_block = "测试服务暂停，未进行外部请求"
    calls = []

    async def fake(s, provider, messages, allow, **kw):
        calls.append((messages, allow))
        meter = budget.Reservation(s, provider, dict(model="模拟问答", max_tokens=80))
        meter.settle(dict(total_tokens=24))
        yield "text", "已按正文处理"

    executed = []
    original_execute = agent.execute

    async def observe(s, tool, args, *rest, **kw):
        try:
            return await original_execute(s, tool, args, *rest, **kw)
        except UnicodeDecodeError:
            executed.append((tool, args.get("name")))
            raise

    server = uvicorn.Server(
        uvicorn.Config(application, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                raise RuntimeError("启动失败")
            await asyncio.sleep(0.03)
        with patch.object(agent, "model", fake), patch.object(
            agent, "execute", observe
        ):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(channel="chrome")
                page = await browser.new_page(
                    viewport=dict(width=1490, height=940),
                    permissions=["clipboard-read", "clipboard-write"],
                )
                errors = []
                page.on("pageerror", lambda e: errors.append(type(e).__name__))
                page.set_default_timeout(9000)
                # 该矩阵验证手动确认模式下的审批范围。
                await page.add_init_script("localStorage.setItem('linger.quickReads', '0')")
                await page.goto(
                    "http://127.0.0.1:"
                    + str(server.servers[0].sockets[0].getsockname()[1])
                )
                await page.wait_for_selector("#intro .indexWarning:visible")
                if await page.is_visible("#orb"):
                    await page.click("#orb")
                for selector in ["#intro .indexWarning:visible", "#today .indexWarning"]:
                    await page.wait_for_selector(selector)
                    assert await page.locator(selector).evaluate(
                        """el => { const r=el.getBoundingClientRect();
                        return r.top >= 0 && r.bottom <= innerHeight &&
                          el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)); }"""
                    ), selector
                    text = await page.inner_text(selector)
                    assert "0/4" in text and "文字匹配" in text and "暂停" in text
                await page.screenshot(path=base / "health.png")
                await page.evaluate('()=>document.querySelector("#lookup").click()')
                q = page.get_by_placeholder("搜索历史发言和 Markdown 记忆")
                await q.fill("城市灯光")
                await q.press("Enter")
                await page.wait_for_selector("article .row pre")
                await q.fill("白鲸云栈未登记编号")
                await q.press("Enter")
                await page.get_by_text("当前文字匹配无结果", exact=False).wait_for()
                assert not await page.locator("article .row pre").count()
                await page.screenshot(path=base / "empty.png")
                await page.click("#close")
                await page.evaluate("id=>openSession(id)", sid)
                await page.select_option("#provider", "ollama")

                async def send(text, approve=False, target=None):
                    await page.fill("#chat textarea", text)
                    await page.click("#send")
                    if approve:
                        await page.get_by_text(
                            "本次只读路径检查", exact=False
                        ).wait_for()
                        if target is not None:
                            assert str(target) in await page.inner_text("#approval")
                            assert await page.locator("#approval .primary").count() == 1
                        await page.click("#approval .primary")
                    await page.wait_for_function("()=>!controller")

                ordinary = [
                    "/预算/工期/质量，请分析如何取舍。",
                    "/选题/采访/成稿请整理成一句中文说明",
                    "/2038/09/15，请确认这种日期写法。",
                    "/19/37 这个比例怎么看？",
                    "/SMTP/IMAP 帮我解释用途。",
                    "请检查字幕/旁白/特效的顺序，包含 5/21 和 GIS/GPS。",
                ]
                for n, text in enumerate(ordinary, 1):
                    await send(text)
                    assert len(calls) == n
                    assert not await page.locator("#log .failureCard").count()
                    assert (
                        "已按正文处理"
                        in await page.locator("#log .assistant").last.inner_text()
                    )
                await send("/回忆 青瓷飞鱼未登录档案")
                empty = await page.locator("#log .assistant").last.inner_text()
                assert "语义索引暂停" in empty and "文字匹配无结果" in empty
                assert "城市灯光" not in empty and len(calls) == len(ordinary)
                matrix = []
                for target in (missing, sample):
                    name = str(target) if target == missing else f"「{target}」"
                    expected = "路径不存在" if target == missing else "路径存在（文件）"
                    for prompt in (
                        f"{name}",
                        f"{name}，有戏吗？",
                        f"帮忙给 {name} 把把脉。",
                        f"今天的谜底就藏在 {name}，你说呢？",
                        f"劳驾往 {name} 那头探个路。",
                        f"把 {name} 当盲盒，里面有啥？",
                        f"{name} 这块地儿，麻烦啦。",
                        f"把灯打到 {name} 上。",
                        f"`ls -l` 的落点选 {name}。",
                        f"读取 {name}",
                        f"请确认 {name} 是否存在。",
                        f"/编排/校验/交接，主角是 {name}。",
                    ):
                        await send(prompt, True, target)
                        result = await page.locator("#log .assistant").last.inner_text()
                        assert expected in result and str(target) in result
                        assert len(calls) == len(ordinary)
                        assert not await page.locator("#log .failureCard").count()
                        matrix.append((prompt, expected))
                for prompt, target, expected in [
                    (f"「{folder}」", folder, "note.md"),
                    (f"`{folder}`", folder, "note.md"),
                    (str(mixed), mixed, "混排文件名校验"),
                    (f"`{sample}`", sample, "星彩标记"),
                    (f"帮我看看「{folder}」里面有什么", folder, "note.md"),
                    (f"读取「{folder}」", folder, "note.md"),
                    (f"「{sample}」", sample, "星彩标记"),
                    (f"把「{sample}」读给我听", sample, "星彩标记"),
                    (f"帮我看看「{sample}」里写了什么", sample, "星彩标记"),
                ]:
                    await send(prompt, True, target)
                    result = await page.locator("#log .assistant").last.inner_text()
                    assert expected in result and str(target) in result
                    assert len(calls) == len(ordinary)
                await page.screenshot(path=base / "preview.png")
                await send(f"`ls -la {missing}` 的结果呢？", True, missing)
                assert (
                    "路径不存在"
                    in await page.locator("#log .assistant").last.inner_text()
                )
                (store.workspace / "delta_51.md").write_text("工作区测试样本")
                for name, expected in [
                    ("/frost_92-lab", "路径不存在"),
                    ("/cairn", "路径不存在"),
                    ("delta_51.md", "路径存在（文件）"),
                    ("./delta_51.md", "路径存在（文件）"),
                ]:
                    prompt = f"今天的主角是 {name}。"
                    await send(prompt, True, name.removeprefix("./"))
                    result = await page.locator("#log .assistant").last.inner_text()
                    assert expected in result and name in result
                    assert len(calls) == len(ordinary)
                    matrix.append((prompt, expected))
                (base / "matrix.tsv").write_text(
                    "".join(f"{q}\t只读确认\t{r}\n" for q, r in matrix)
                )
                await send(f"针对 {mixed}，跑一次 ls", True, mixed)
                result = await page.locator("#log .assistant").last.inner_text()
                assert "路径存在（文件）" in result and str(mixed) in result
                assert not store.rows("SELECT 1 FROM pi_usage")
                await send(f"请确认「{sample}」在不在，我只需要知道是否存在。", True)
                assert (
                    "路径存在（文件）"
                    in await page.locator("#log .assistant").last.inner_text()
                )
                await send(f"ls 「{sample}」", True)
                assert (
                    "路径存在（文件）"
                    in await page.locator("#log .assistant").last.inner_text()
                )
                await send(f"读取「{sample}」", True)
                assert (
                    "星彩标记"
                    in await page.locator("#log .assistant").last.inner_text()
                )
                assert len(calls) == len(ordinary)
                await send(f"请确认路径{missing}在吗？不要修改文件。", True)
                assert (
                    "路径不存在"
                    in await page.locator("#log .assistant").last.inner_text()
                )
                retry = page.get_by_text("按普通文本发送", exact=True)
                transient = page.locator("#log .failureCard[data-retry-path]")
                uncertain = f"分析 {base}/.private-check 的问题"
                await send(uncertain)
                await retry.click()
                await page.wait_for_function("()=>!controller")
                assert not await transient.count() and not await retry.count()
                assert not calls[-1][1] and "星彩标记" not in str(calls)
                await send(uncertain)
                await retry.wait_for()
                await page.fill("#chat textarea", f"ls {missing}")
                assert not await retry.count() and not await transient.count()
                await send(f"ls {missing}", True)
                assert (
                    "不存在" in await page.locator("#log .assistant").last.inner_text()
                )
                await send(uncertain)
                await retry.wait_for()
                # 不触发 input 事件的发送同样要使上一轮失效。
                await page.evaluate(
                    '()=>sendChat("如何划分里程碑？",null,"",false,true)'
                )
                await send("请用十个字概括。")
                assert not await transient.count() and not await retry.count()
                assert len(calls) == len(ordinary) + 3
                await page.select_option("#provider", "offline")
                (store.workspace / "tide-clock-631.md").write_bytes(
                    bytes([255, 254, 253])
                )
                await send("/读取 tide-clock-631.md", True)
                assert executed == [("read", "tide-clock-631.md")]
                card = page.locator("#log .failureCard").last
                for label in (
                    "阶段",
                    "模型 / 工具",
                    "错误类别",
                    "副作用",
                    "已完成",
                    "未完成",
                    "下一步",
                    "运行标识",
                    "read",
                ):
                    assert label in await card.inner_text(), label
                await card.get_by_text("复制运行标识", exact=True).click()
                copied = await page.evaluate("navigator.clipboard.readText()")
                assert copied and copied in await card.inner_text()
                await card.get_by_text("查看本次请求记录", exact=True).click()
                records = card.locator(".requestRecords")
                await records.get_by_text("执行失败").wait_for()
                assert "tide-clock-631" not in await records.inner_text()
                await page.screenshot(path=base / "tool-error.png")
                await page.reload()
                await page.wait_for_selector("#log .failureCard")
                assert copied in await page.inner_text("#log .failureCard")
                await send("/时间")
                assert not await page.locator("#log .failureCard button").count()
                await page.reload()
                await page.wait_for_selector("#log .failureCard")
                assert copied in await page.inner_text("#log .failureCard")
                assert not await page.locator("#log .failureCard button").count()
                await page.screenshot(path=base / "expired.png")
                budget.pi_record(store, sid, "Pi 模拟只读", "sample-run")
                await page.evaluate('()=>document.querySelector("#budget").click()')
                await page.get_by_text("高级 · 今日用量明细", exact=False).click()
                result = await page.inner_text("article")
                assert (
                    "9 次请求 · 216 tokens" in result
                    and "未计量" in result
                    and "¥0" not in result
                    and "Pi 模拟只读" in result
                )
                await page.screenshot(path=base / "meter.png")
                await page.evaluate('()=>api("history/private-sample").catch(warn)')
                panel_error = page.locator("#warning .failureCard")
                await panel_error.get_by_text("查看本次请求记录", exact=True).click()
                await panel_error.locator(".requestRecords").get_by_text(
                    "/api/history/{sid} · HTTP 422", exact=False
                ).wait_for()
                assert "private-sample" not in await panel_error.inner_text()
                assert "修正输入后再提交" in await panel_error.inner_text()
                await page.screenshot(path=base / "panel-error.png")
                assert not errors, errors
                await browser.close()
    finally:
        server.should_exit = True
        await task
        restored = Store(root)
        model_roles.save(
            restored,
            model_roles.Roles(
                main=original["main"],
                mem=original["mem"],
                embed=original["embed"],
                revision=model_roles.settings(restored)["revision"],
            ),
        )
        service_profiles.delete(restored, ident, "embedding")
        restored.db.close()


if __name__ == "__main__":
    base = Path(tempfile.mkdtemp(prefix=f"linger-phase0-{date.today()}-"))
    print(base, flush=True)
    asyncio.run(check(base))
