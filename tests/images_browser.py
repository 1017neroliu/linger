"""隔离素材和图片服务协议，验证真实 Chrome、后台任务及本机图片处理。"""

import asyncio
import json
import base64
import tempfile
import sys
from pathlib import Path
import uvicorn
from playwright.async_api import async_playwright
from app import create_app
import workers_images as images


async def check(root, out):
    out.mkdir(exist_ok=True, parents=True)
    paths = list(sorted(Path("web/linger-v11").glob("0[1-9]*.png")))[:7]
    metrics = {}
    app = create_app(root)
    refs = []
    calls = []
    stopped = asyncio.Event()

    class Fake:
        def __init__(self, *args):
            pass

        async def profile(self, text, current):
            calls.append(text)
            if len(calls) == 1:
                try:
                    await asyncio.sleep(60)
                finally:
                    stopped.set()
            if len(calls) == 2:
                raise images.ImageError("模拟额度不足")
            return dict(current, details=text)

        async def image(self, prompt, reference):
            refs.append(reference)
            return base64.b64encode(paths[(len(refs) - 1) % 6].read_bytes()).decode()

    app.state.image_provider = Fake
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            p = await browser.new_page(viewport=dict(width=1360, height=900))
            p.set_default_timeout(15000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))

            async def click(name):
                await p.get_by_text(name, exact=True).first.click()

            async def shot(name):
                await p.screenshot(path=out / (name + ".png"))

            async def verify_main(label, pose="idle"):
                await p.wait_for_selector(f".rasterActor[data-pose={pose}]")
                result = await p.evaluate("""async pose=>{
                  const frames=portrait.info().active_pack.frames, main='data:image/png;base64,'+frames.idle;
                  const actor=document.querySelector('.rasterActor');await actor.decode();
                  const avatar=getComputedStyle(document.querySelector('#log .assistant'),'::before').backgroundImage;
                  const scene=document.querySelector('#scene').getBoundingClientRect();
                  const rect=actor.getBoundingClientRect();
                  return {rail:actor.src==='data:image/png;base64,'+frames[pose] && document.querySelectorAll('#actor img').length===1,
                    footer:document.querySelector('#face img').src===main,top:document.querySelector('#topPortrait').src===main,
                    message:avatar.includes(main),orb:document.querySelector('#orb img').src===main,
                    centered:Math.abs((scene.left+scene.right-rect.left-rect.right)/2)<10,
                    visible:scene.top>=0&&scene.bottom<=innerHeight};
                }""", pose)
                metrics[label] = result
                assert all(result.values()), result

            async def measure(n):
                bounds = await p.evaluate("""async()=>Promise.all(Object.values(portrait.info().active_pack.frames).map(async v=>{
                 const img=new Image();img.src='data:image/png;base64,'+v;await img.decode();const c=document.createElement('canvas');c.width=c.height=768;const ctx=c.getContext('2d');ctx.drawImage(img,0,0);const pix=ctx.getImageData(0,0,768,768).data;let l=768,t=768,r=0,b=0;
                 for(let i=0;i<768*768;i++)if(pix[i*4+3]>16){const x=i%768,y=Math.floor(i/768);l=Math.min(l,x);t=Math.min(t,y);r=Math.max(r,x);b=Math.max(b,y)}return [Math.max(r-l+1,b-t+1)/768,(l+r+1)/2,(t+b+1)/2]}))""")
                (out / f"bounds-{n}.json").write_text(json.dumps(bounds, indent=2))
                assert all(
                    0.7 <= side <= 0.85 and abs(x - 384) < 4 and abs(y - 384) < 4
                    for side, x, y in bounds
                )

            async def applied():
                await p.wait_for_selector("#dresser", state="hidden")

            try:
                await p.goto(
                    "http://127.0.0.1:"
                    + str(server.servers[0].sockets[0].getsockname()[1])
                )
                await click("挑选伙伴形象")
                await p.wait_for_selector("#lookText")
                await click("在线生图 · 未配置")
                assert not await p.is_visible('#dresser label input[type=checkbox] >> visible=true')
                assert '上传素材包' in await p.inner_text('.generationMode')
                await shot("01-guide")
                await click("先用默认形象")
                await p.fill("#chat textarea", "/时间")
                await p.click("#send")
                await p.wait_for_selector("#log .assistant")
                await p.wait_for_selector("#new:enabled")
                await p.evaluate("setMood('idle')")
                await p.click(".avatarMenu summary")
                await p.click("#dress")
                await click("上传素材包")
                for n in (1, 6):
                    if n > 1:
                        await p.click("#dress")
                        await click("上传素材包")
                    await p.set_input_files("#poseFiles", paths[:1] if n == 1 else paths[1:7])
                    await p.wait_for_selector("#dresser .lookButtons .primary:enabled")
                    await shot("02-pack" + str(n))
                    await click("确认应用")
                    await applied()
                    await p.wait_for_selector(".rasterActor")
                    await p.wait_for_timeout(300)
                    assert await p.evaluate(
                        "new Set(['#face img','#orb img','.reactor img'].map(s=>document.querySelector(s).src)).size===1 && document.documentElement.style.getPropertyValue('--assistant-icon').includes(document.querySelector('#orb img').src)"
                    )
                    assert (
                        await p.evaluate(
                            "Object.keys(portrait.info().active_pack.frames).length"
                        )
                        == n
                    )
                    assert await p.evaluate(
                        "!!document.querySelector('.rasterActor').style.transform"
                    )
                    await verify_main(f"upload-{n}")
                    await measure(n)
                    if n == 1:
                        first = await p.get_attribute("#face img", "src")
                    else:
                        assert first != await p.get_attribute("#face img", "src")
                    await shot("03-actor" + str(n))
                    await p.click("#fold")
                    await p.wait_for_selector("#orb")
                    await shot("04-orb")
                    await p.click("#orb")
                await p.click("#previewPoses")
                assert await p.locator(".poseStrip button").count() == 6
                for i in range(6):
                    await p.locator(".poseStrip button").nth(i).click()
                    assert await p.locator(".posePreview").get_attribute("src") == await p.locator(".poseStrip img").nth(i).get_attribute("src")
                await shot("04-preview")
                await p.set_viewport_size(dict(width=390, height=844))
                await shot("04-mobile-preview")
                assert await p.evaluate("dialog.scrollWidth<=dialog.clientWidth")
                await p.click("#close")
                if await p.is_visible("#orb"):
                    await p.click("#orb")
                await p.wait_for_timeout(300)
                await p.eval_on_selector(".railContent", "el=>el.scrollTop=el.scrollHeight")
                await shot("04-mobile-rail")
                await p.eval_on_selector('.railContent','el=>el.scrollTop=0')
                await verify_main("mobile-scroll")
                await p.eval_on_selector('.railContent','el=>el.scrollTop=el.scrollHeight')
                await p.click('#fold')
                await p.click('#orb')
                await p.wait_for_timeout(350)
                assert await p.eval_on_selector('.railContent','el=>el.scrollTop===0')
                await verify_main('mobile-reopen')
                await shot('04-reopen')
                await p.set_viewport_size(dict(width=1360, height=900))
                await p.wait_for_timeout(350)
                await p.eval_on_selector(".railContent", "el=>el.scrollTop=el.scrollHeight")
                await shot("04-scroll")
                await p.eval_on_selector('.railContent','el=>el.scrollTop=0')
                await verify_main("scroll")
                for pose in ("thinking", "working", "error", "done", "waiting"):
                    await p.evaluate("pose=>setMood(pose)", pose)
                    await verify_main(pose, pose)
                await p.wait_for_selector(".rasterActor[data-pose=waiting]")
                await shot("05-wait")
                await p.evaluate("setMood('idle')")
                await p.mouse.move(0, 260)
                await p.wait_for_timeout(150)
                left = await p.eval_on_selector(
                    ".rasterActor", "img=>img.style.transform"
                )
                await p.mouse.move(1355, 260)
                await p.wait_for_timeout(150)
                right = await p.eval_on_selector(
                    ".rasterActor", "img=>img.style.transform"
                )
                (out / "pointer.json").write_text(json.dumps([left, right]))
                assert "rotate(-" in left and "rotate(-" not in right
                await p.click("#undoLook")
                await p.click("#dangerAccept")
                await p.wait_for_timeout(400)
                await verify_main("rollback")
                assert first == await p.get_attribute("#face img", "src")
                await shot("05-rollback")
                await p.reload()
                await p.wait_for_selector("#log .assistant")
                await verify_main("reload")
                await p.click("#companion")
                await p.locator(".faces button").nth(1).click()
                assert not await p.locator(".faces button").evaluate_all("els=>els.some(b=>/[a-f0-9]{12,}/i.test(b.title+b.ariaLabel))")
                await click("移除头像")
                await shot("confirm-remove")
                await p.click("#dangerCancel")
                assert await p.locator(".faces button").count() == 3
                await click("保存形象与称呼")
                await p.wait_for_selector("dialog", state="hidden")
                assert await p.evaluate("Object.keys(portrait.info().active_pack.frames).length") == 6
                await verify_main("history")
                await p.click(".avatarMenu summary")
                await shot("05-history")
                await p.click("#undoLook")
                await shot("confirm-rollback")
                await p.click("#dangerCancel")
                assert await p.evaluate("Object.keys(portrait.info().active_pack.frames).length") == 6
                await p.click("#undoLook")
                await p.click("#dangerAccept")
                await p.wait_for_timeout(400)
                assert await p.evaluate("Object.keys(portrait.info().active_pack.frames).length") == 1
                await verify_main("second-rollback")
                (out / "sync.json").write_text(json.dumps(metrics, indent=2))
                ref = await p.evaluate("portrait.info().active_pack.reference")
                assert (
                    await p.evaluate(
                        "Object.keys(portrait.info().active_pack.frames).length"
                    )
                    == 1
                )
                await p.click("#dress")
                await click("设置 Cloudflare")
                await p.fill("[name=cfAccount]", "f" * 32)
                await p.fill("[name=cfToken]", "isolated-fixture-token")
                await click("保存生图设置")
                await p.get_by_text("已保存，尚未验证权限", exact=False).wait_for()
                await click("返回定制")
                mode = p.get_by_label('从空白开始',exact=True)
                await mode.check()
                assert await mode.is_enabled()
                await mode.uncheck()
                await p.fill("#lookText", "protocol")
                await click("生成两张候选")
                await p.get_by_text("整理人物档案", exact=False).first.wait_for()
                await p.reload()
                await p.click(".avatarMenu summary")
                await p.click("#dress")
                await p.get_by_text("整理人物档案", exact=False).first.wait_for()
                assert await p.is_disabled('#dresser [aria-busy=true]')
                await shot("06-recover")
                await click("取消生成")
                await p.wait_for_selector(".retryDesign")
                assert stopped.is_set()
                await click("重试生成")
                await p.get_by_text("模拟额度不足", exact=False).first.wait_for()
                await shot("07-retry")
                await p.click("#inbox")
                await p.locator(".entryTitle", has_text="形象设计失败").first.click()
                await shot("07-inbox")
                await p.locator("#inboxView").get_by_text("重试生成", exact=True).click()
                await click("方案 2")
                await shot("08-preview")
                await click('上传素材包')
                await click('在线生图 · Cloudflare')
                assert await p.locator('.imageTiles button[aria-pressed=true]').inner_text()=='方案 2'
                await shot('08-restored')
                assert refs == [ref, ref]
                for n in (1, 2):
                    candidate = await p.evaluate(
                        "async()=> (await api('character/tasks/'+(await api('character/latest')).id)).result.candidates[1].reference"
                    )
                    await click("继续修改选中的候选")
                    await p.fill("#lookText", f"edit {n}")
                    await click("生成两张候选")
                    await click("方案 2")
                    assert refs[-2:] == [candidate] * 2
                    await shot("08-edit" + str(n))
                await click("确认应用")
                await p.get_by_text("五张状态姿态已就绪", exact=False).first.wait_for(
                    timeout=45000
                )
                await p.wait_for_timeout(500)
                assert (
                    await p.evaluate(
                        "Object.keys(portrait.info().active_pack.frames).length"
                    )
                    == 6
                )
                assert (
                    refs[6:]
                    == [await p.evaluate("portrait.info().active_pack.reference")] * 5
                )
                assert "已等待" not in await p.inner_text("#fitNote")
                await shot("09-poses")
                await p.click("#previewPoses")
                assert await p.locator(".poseStrip button").count() == 6
                await shot("09-generated-preview")
                await p.click('#close')
                await p.click('#companion')
                await click('移除头像')
                await p.click('#dangerAccept')
                await p.locator('.removeFeedback',has_text='已移除').wait_for()
                assert await p.evaluate('!portrait.profile().avatar')
                await shot('10-removed')
                await p.reload()
                await p.wait_for_selector('#actor.snowPack img.visible')
                assert await p.evaluate('!portrait.profile().avatar&&Object.keys(portrait.info().packs).length===2')
                assert not errors, errors
                print("images browser OK", len(refs), len(calls))
            except Exception:
                print(errors, await p.locator("#dresser").inner_text())
                await shot("failure")
                raise
            finally:
                await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, Path(sys.argv[1])))
