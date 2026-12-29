"""仅在隔离资料库与本机模拟服务中验证记忆操作，保留日期标记会话。"""

import asyncio
import json
from datetime import date
from pathlib import Path
import tempfile
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright
import agent
from app import create_app
from core import model_roles
from storage import Store


async def check(base):
    root = base / "private"
    app = create_app(root)
    s = app.state.discovery.store
    sid = s.db.execute(
        "INSERT INTO sessions(title) VALUES(?)", (f"[test] {date.today()} 整理与撤回",)
    ).lastrowid
    s.add(sid, "user", "每次验收报告总会把风险排在第一段。")
    s.add(sid, "user", "每周都要给潮汐计划整理一个进度表。")
    s.add(sid, "user", "不要记录我的工作习惯")
    model_roles.save(
        s,
        model_roles.Roles(
            main="session",
            mem="ollama",
            embed="keyword",
            revision=model_roles.settings(s)["revision"],
        ),
    )
    calls = []

    async def fake(store, provider, messages, allow, **kw):
        if "response_format" not in kw:
            yield "text", "好的。"
            return
        assert not allow
        calls.append(json.loads(messages[-1]["content"]))
        if len(calls) > 1:
            yield (
                "text",
                json.dumps(
                    dict(
                        items=[
                            dict(
                                kind="偏好",
                                topic="周会安排",
                                summary="周会固定在周三下午",
                                sources=[1],
                                conflict=False,
                            )
                        ]
                    )
                ),
            )
            return
        yield (
            "text",
            json.dumps(
                dict(
                    items=[
                        dict(
                            kind="偏好",
                            topic="验收报告",
                            summary="验收报告先写风险",
                            sources=[2],
                            conflict=False,
                        ),
                        dict(
                            kind="日记",
                            topic="周会记录",
                            summary="今天核对了潮汐计划进度表",
                            sources=[1],
                            conflict=False,
                        ),
                        dict(
                            kind="长期",
                            topic="潮汐计划",
                            summary="每周维护潮汐计划进度表",
                            sources=[1],
                            conflict=False,
                        ),
                    ]
                )
            ),
        )

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        with patch.object(agent, "model", fake):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(channel="chrome")
                p = await browser.new_page(viewport={"width": 1450, "height": 940})
                p.set_default_timeout(6500)
                errors = []
                p.on("pageerror", lambda e: errors.append(e.name))
                await p.goto(
                    "http://127.0.0.1:"
                    + str(server.servers[0].sockets[0].getsockname()[1])
                )
                await p.wait_for_function("()=>!!data")
                await p.evaluate('()=>desk("整理")')

                def button(text):
                    return p.get_by_role("button", name=text, exact=True)

                await button("立即整理").click()
                await button("总结选中资料").click()
                await p.click("#dangerCancel")
                assert not calls
                await button("总结选中资料").click()
                await p.click("#dangerAccept")
                await button("确认保存到用户档案").wait_for()
                assert len(calls) == 1 and len(calls[0]) == 2
                await p.screenshot(path=base / "review.png")
                await p.locator('form:has-text("确认保存到用户档案") textarea').fill(
                    "验收报告优先呈现风险"
                )
                await button("确认保存到用户档案").click()
                await p.get_by_text("验收报告优先呈现风险", exact=True).wait_for()
                await button("确认保存到长期记忆").click()
                await p.get_by_text(
                    "已保存 · 长期记忆 · 潮汐计划", exact=True
                ).wait_for()
                await button(f"确认保存到日记 · {date.today()}").click()
                await p.get_by_text(
                    f"已保存 · 日记 · {date.today()} · 周会记录", exact=True
                ).wait_for()
                await p.evaluate("()=>openNotes()")
                await p.get_by_text("验收报告优先呈现风险", exact=True).wait_for()
                await p.screenshot(path=base / "profile.png")
                await p.get_by_label("记忆文件").select_option("MEMORY.md")
                await p.get_by_text("每周维护潮汐计划进度表", exact=True).wait_for()
                selector = p.get_by_label("记忆文件")
                assert (
                    "已保存 1 条"
                    in await selector.locator("option:checked").inner_text()
                )
                editor = p.get_by_label("记忆内容")
                assert not await editor.is_visible()
                await p.screenshot(path=base / "long-term.png")
                await selector.select_option(f"{date.today()}.md")
                await p.get_by_text("今天核对了潮汐计划进度表", exact=True).wait_for()
                assert (
                    "已保存 1 条"
                    in await selector.locator("option:checked").inner_text()
                )
                assert not await editor.is_visible()
                await p.screenshot(path=base / "diary.png")
                await p.get_by_text("添加手写笔记", exact=True).click()
                await editor.fill("测试中的手写草稿")
                await selector.select_option("MEMORY.md")
                await selector.select_option(f"{date.today()}.md")
                assert await editor.input_value() == "测试中的手写草稿"
                await selector.select_option("MEMORY.md")
                await button("撤回总结").click()
                await p.click("#dangerAccept")
                await button("撤回总结").wait_for(state="detached")
                assert (
                    "已保存"
                    not in await selector.locator("option:checked").inner_text()
                )
                assert await editor.is_visible()
                await p.get_by_text("长期记忆还没有记录", exact=False).wait_for()
                assert not errors, errors
                await p.evaluate('()=>desk("整理")')
                await button("模型用途与自动总结").click()
                await p.locator(".candidateConsent input").first.wait_for()
                assert await p.locator(".candidateConsent").evaluate_all(
                    "els=>els.length===2 && els.every(e=>e.getBoundingClientRect().bottom<innerHeight)"
                )
                await p.locator(".candidateConsent input").first.check()
                await p.locator(".candidateConsent input").last.check()
                await p.screenshot(path=base / "summary-settings.png")
                await button("保存自动总结设置").click()
                await p.click("#dangerAccept")
                await p.get_by_text("允许自动保存偏好？", exact=True).wait_for()
                await p.click("#dangerAccept")
                await p.wait_for_function("()=>data.model_roles.auto_save")
                await p.evaluate('()=>desk("整理")')
                await p.get_by_text("后台总结已开启", exact=False).wait_for()
                await p.screenshot(path=base / "enabled.png")
                await p.click("#close")
                await p.evaluate("id=>openSession(id)", sid)
                await p.select_option("#provider", "ollama")
                text = "团队周会一般都放在周三下午。"
                await p.fill("#chat textarea", text)
                await p.click("#send")
                await p.wait_for_function("()=>!controller")
                assert (
                    s.db.execute(
                        "SELECT count(*) FROM memory_candidates WHERE state='待总结'"
                    ).fetchone()[0]
                    == 1
                )
                # 仅在测试库缩短排队延时，由应用自己的 worker 消费。
                s.db.execute(
                    "UPDATE memory_candidates SET after=0 WHERE state='待总结'"
                )
                for _ in range(80):
                    if len(calls) == 2:
                        break
                    await asyncio.sleep(0.1)
                assert len(calls) == 2 and [d["原文"] for d in calls[-1]] == [text]
                await p.evaluate("()=>openNotes()")
                await p.get_by_text(
                    "待确认 · 用户档案 · 周会安排", exact=True
                ).wait_for()
                await p.screenshot(path=base / "automatic.png")
                assert not errors, errors
                await browser.close()
    finally:
        server.should_exit = True
        await task
        restored = Store(root)
        model_roles.save(
            restored,
            model_roles.Roles(
                main="session",
                mem="off",
                embed="auto",
                revision=model_roles.settings(restored)["revision"],
            ),
        )
        restored.db.close()


if __name__ == "__main__":
    base = Path(tempfile.mkdtemp(prefix=f"linger-summaries-{date.today()}-"))
    print(base, flush=True)
    asyncio.run(check(base))
