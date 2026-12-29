"""隔离 Chrome + llama.cpp 实际推理。参数为本地 GGUF 路径、证据输出目录。"""

import asyncio
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import httpx
import uvicorn
from llama_cpp import Llama
from playwright.async_api import async_playwright

from app import create_app
from core import file_access


async def check(base, gguf, out):
    out.mkdir(exist_ok=True, parents=True)
    engine = Llama(model_path=str(gguf), n_ctx=4096, n_threads=4, verbose=False)
    app = create_app(base / "private")
    store = app.state.discovery.store
    # 临时资料库的内建 Ollama 协议别名不代表本次推理引擎。
    original_config = store.model_config

    def label(provider):
        row = original_config(provider)
        return (
            dict(row, name="隔离 CPU 推理", model=gguf.name)
            if provider == "ollama"
            else row
        )

    store.model_config = label
    calls, matrix = [], []
    sample = base / "harbor"
    sample.mkdir()
    note = sample / "lantern.md"
    note.write_text("中庭灯已点亮")
    (store.workspace / "broken.md").write_bytes(b"\xff\xff")

    # 保留 agent.model 的真实请求体与流式解析，只把 HTTP 传输接到隔离 CPU 推理引擎。
    class LocalInference(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request):
            assert str(request.url) == "http://127.0.0.1:11434/v1/chat/completions"
            body = json.loads(request.content)
            assert not body.get("tools")
            messages = body["messages"]
            raw = await asyncio.to_thread(
                engine.create_chat_completion,
                messages=messages,
                temperature=0,
                max_tokens=220,
            )
            result = raw["choices"][0]["message"]["content"]
            system = messages[0]["content"]
            calls.append(
                dict(
                    question=messages[-1]["content"],
                    field=next(
                        line
                        for line in system.splitlines()
                        if line.startswith("UserProfile.address=")
                    ),
                    inventory=file_access.description() in system,
                    tools=False,
                    raw=result,
                )
            )
            (out / "model.json").write_text(
                json.dumps(calls, ensure_ascii=False, indent=2)
            )
            event = json.dumps(
                {"choices": [{"delta": {"content": result}}], "usage": raw["usage"]}
            )
            return httpx.Response(200, text="data: " + event + "\n\ndata: [DONE]\n\n")

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                await task
            await asyncio.sleep(0.05)
        with patch("httpx._client.AsyncHTTPTransport", LocalInference):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(channel="chrome")
                page = await browser.new_page(viewport={"width": 1480, "height": 950})
                page.set_default_timeout(45000)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(
                    "http://127.0.0.1:"
                    + str(server.servers[0].sockets[0].getsockname()[1])
                )
                await page.wait_for_selector("#examples button")
                await page.select_option("#provider", "ollama")

                async def send(text, approval=None, shot=None):
                    await page.fill("#chat textarea", text)
                    await page.click("#send")
                    assert not await page.input_value("#chat textarea")
                    await page.wait_for_function(
                        '()=>!controller || !document.querySelector("#approval").hidden'
                    )
                    shown = await page.is_visible("#approval")
                    assert shown == (approval is not None), (
                        text,
                        shown,
                        await page.inner_text("#log"),
                    )
                    if shown:
                        if approval != "address":
                            assert "本次只读路径检查" in await page.inner_text(
                                "#approval"
                            )
                            assert "不跨请求复用" in await page.inner_text("#approval")
                        if shot:
                            await page.screenshot(path=out / shot)
                        await page.click(
                            "#approval .primary"
                            if approval
                            else "#approval button:not(.primary)"
                        )
                    await page.wait_for_function("()=>!controller")
                    assert not await page.input_value("#chat textarea")
                    last = page.locator("#log > div").last
                    return (
                        await last.locator(".markdown").first.inner_text()
                        if await last.locator(".markdown").count()
                        else await last.inner_text()
                    )

                await send("以后叫我 青禾", "address")
                original = await page.evaluate("sid")
                for mode, question in [
                    ("new", "你平时该如何称呼我？"),
                    ("reload", "你记得我让你叫什么吗？我的称呼是什么？"),
                    ("switch", "我希望你怎么叫我？"),
                ]:
                    if mode == "new":
                        await page.evaluate("openSession(0)")
                    elif mode == "reload":
                        await page.reload()
                        await page.wait_for_selector("#log .assistant")
                    else:
                        await page.evaluate("id=>openSession(id)", original)
                    await page.select_option("#provider", "ollama")
                    count = len(calls)
                    answer = await send(question)
                    current = await page.evaluate(
                        'async()=> (await api("profile")).profile.address'
                    )
                    assert (
                        current == "青禾"
                        and current in answer
                        and len(calls) == count + 1
                    ), (answer, calls)
                    assert calls[-1]["raw"].strip('[]「」" ') == current, calls[-1]
                    assert current not in calls[-1]["question"]
                    assert calls[-1]["field"] == 'UserProfile.address="青禾"'
                    calls[-1].update(
                        stage=mode,
                        settings=current,
                        input=question,
                        answer=answer,
                        sid=await page.evaluate("sid"),
                    )
                    await page.screenshot(path=out / f"address-{mode}.png")
                await page.evaluate("openSession(0)")
                await page.select_option("#provider", "ollama")
                for i, (question, approve, expected) in enumerate(
                    [
                        (
                            f"能替我核实一下「{base}/indigo-87」还在不在吗？",
                            True,
                            "路径不存在",
                        ),
                        (
                            f"「{sample}/unopened.txt」这边有眉目么？",
                            True,
                            "路径不存在",
                        ),
                        (f"把「{sample}」这一层的文件列出来。", True, "lantern.md"),
                        (f"劳驾读一读「{note}」的正文。", True, "中庭灯已点亮"),
                        ("按 Unix 的惯例，/var/log 用来存放哪类资料？", None, "日志"),
                        ("讲讲 /usr/bin 在 Linux 层次结构中的用途。", None, "执行"),
                        (f"「{note}」这事你有什么想法？", False, "未读取本机文件"),
                    ]
                ):
                    count = len(calls)
                    result = await send(
                        question, approve, "approval.png" if i == 0 else None
                    )
                    matrix.append(
                        dict(
                            question=question,
                            approval=approve is not None,
                            accepted=approve,
                            result=result,
                        )
                    )
                    (out / "paths.json").write_text(
                        json.dumps(matrix, ensure_ascii=False, indent=2)
                    )
                    assert expected in result and len(calls) == count + int(
                        approve is not True
                    ), (question, result)
                assert str(note) not in str(calls)
                assert "Markdown" in calls[-1]["raw"]
                answer = await send("你能列目录吗？")
                assert file_access.description() in answer and calls[-1]["inventory"]
                assert calls[-1]["raw"] == file_access.description()
                calls[-1]["answer"] = answer
                (out / "model.json").write_text(
                    json.dumps(calls, ensure_ascii=False, indent=2)
                )
                await page.screenshot(path=out / "capabilities.png")
                await send("请读取「" + str(store.root / "hidden.md") + "」")
                assert await page.locator("#log .failureCard").count()
                await page.screenshot(path=out / "rejected-empty.png")
                assert not await page.input_value("#chat textarea")
                await page.locator(".dismissFailure").last.click()
                await send("/读取 broken.md", True)
                await page.screenshot(path=out / "before-close.png")
                await page.locator(".dismissFailure").last.click()
                await page.reload()
                await page.wait_for_selector("#log .closedFailure")
                assert not await page.locator(
                    ".closedFailure button,.closedFailure [role=button]"
                ).count()
                await page.screenshot(path=out / "closed.png")
                avatars = []
                for state in ["default", "changed"]:
                    if state == "changed":
                        await page.evaluate("""async()=>{
                          const canvas=document.createElement('canvas');canvas.width=canvas.height=256;
                          const img=new Image();img.src='/linger-v11/03-look-around.png';await img.decode();
                          canvas.getContext('2d').drawImage(img,0,0,256,256);
                          const avatar=await api('pictures',{png:canvas.toDataURL().split(',')[1]});
                          const p=(await api('profile')).profile;
                          await api('profile',{...p,avatar});applyIdentity(await api('profile'));
                        }""")
                    await page.evaluate("personal()")
                    info = await page.evaluate("""async()=>{
                      const url=document.querySelector('#topPortrait').src;
                      const equal=s=>document.querySelector(s)?.src===url;
                      const head=document.querySelector('.personal .currentPortrait');await head.decode();
                      return {settings:equal('.personal .currentPortrait'),selected:equal('.faces .currentPortrait'),
                        rail:equal('.rasterActor')||snowPortrait.mainImage()===url,footer:equal('#face img'),orb:equal('#orb img'),
                        message:getComputedStyle(document.querySelector('#log .assistant'),'::before').backgroundImage.includes(url),
                        loaded:head.naturalWidth>0};}""")
                    avatars.append(info)
                    (out / "avatars.json").write_text(json.dumps(avatars, indent=2))
                    assert all(info.values()), info
                    await page.screenshot(path=out / f"portrait-{state}.png")
                    await page.click("#close")
                assert not errors, errors
                await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="linger-check-") as base:
        asyncio.run(check(Path(base), Path(sys.argv[1]), Path(sys.argv[2])))
