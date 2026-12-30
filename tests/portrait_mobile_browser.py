"""在独立资料库检查手机预览、参考图入口与伙伴栏滚动。"""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright

from app import create_app


async def check(root, out):
    out.mkdir(parents=True, exist_ok=True)
    server = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            page = await browser.new_page(
                viewport=dict(width=390, height=844), has_touch=True, is_mobile=True
            )
            page.set_default_timeout(9000)
            metrics = {}
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            async def shot(name):
                await page.wait_for_timeout(350)
                overflow = await page.evaluate(
                    """()=>[...document.querySelectorAll('html,body,main,section,dialog[open],#rail.shown .railContent,#today,#dresser,.poseStrip,.imageSettings')].filter(n=>n.clientWidth&&n.scrollWidth>n.clientWidth+1).map(n=>[n.className,n.id,n.scrollWidth-n.clientWidth])"""
                )
                await page.screenshot(path=out / (name + ".png"))
                print(name, overflow, flush=True)
                assert not overflow, overflow
                metrics[name] = {"overflow": overflow}

            await page.goto(
                "http://127.0.0.1:" + str(server.servers[0].sockets[0].getsockname()[1])
            )
            await page.get_by_text("挑选伙伴形象", exact=True).click()
            await page.get_by_text("在线生图 · 未配置", exact=True).wait_for()
            assert not await page.get_by_label("从空白开始", exact=True).is_visible()
            await shot("01-blank")
            await page.get_by_text("设置 Cloudflare", exact=True).click()
            model = page.locator("[name=cfModel]")
            assert await model.input_value() == "klein"
            await shot("02-klein")
            await model.select_option("schnell")
            await shot("03-schnell")
            await page.click("#up")
            await page.get_by_text("先用默认形象", exact=True).click()
            await page.evaluate(
                'due=>api("jobs",{kind:"reminder",text:"核对伙伴栏日期和提醒文字是否完整显示",due})',
                time.time() + 60,
            )
            await page.evaluate("daily.sync()")
            await page.click("#orb")
            await page.wait_for_selector("#today > strong")
            await shot("04-rail")
            await page.click(".avatarMenu summary")
            await page.click("#previewPoses")
            strip = page.locator(".poseStrip button")
            assert await strip.count() == 9
            for i in range(9):
                await strip.nth(i).click()
                await page.wait_for_timeout(150)
                data = await page.evaluate(
                    """async()=>{
                    const img=document.querySelector('.posePreview');await img.decode();
                    const b=img.getBoundingClientRect(),title=document.querySelector('dialog .title').getBoundingClientRect();
                    return {name:img.alt,top:b.top,bottom:b.bottom,titleEnd:title.bottom,fit:getComputedStyle(img).objectFit,selected:document.querySelector('.poseStrip [aria-pressed=true] img').src===img.src,caption:img.nextElementSibling.textContent};}"""
                )
                metrics.setdefault("poses", []).append(data)
                if data["name"] == "伸懒腰":
                    await shot("05-stretch")
                assert (
                    data["selected"]
                    and data["fit"] == "contain"
                    and data["titleEnd"] <= data["top"]
                    and data["bottom"] <= 844
                    and data["name"] in data["caption"]
                ), data
            await page.click("#close")
            # 精简后的待办在正常高度下可完整显示，缩短视口验证滚动。
            await page.set_viewport_size(dict(width=390, height=480))
            await page.locator("#today > strong").evaluate(
                'e=>e.scrollIntoView({block:"start"})'
            )
            await shot("06-scrolled")
            metrics["rail"] = await page.evaluate(
                """()=>{
              const rect=s=>document.querySelector(s).getBoundingClientRect(),date=rect('#today > strong'),reminder=rect('#today p'),area=rect('.railContent');
              return {scroll:document.querySelector('.railContent').scrollTop,sceneEnd:rect('#scene').bottom,dateTop:date.top,reminderBottom:reminder.bottom,top:area.top,bottom:area.bottom,reminder:document.querySelector('#today p').textContent};}"""
            )
            r = metrics["rail"]
            print(r, flush=True)
            assert (
                r["scroll"] > 0
                and r["sceneEnd"] <= r["dateTop"]
                and r["top"] <= r["dateTop"]
                and r["reminderBottom"] <= r["bottom"]
                and "核对伙伴栏" in r["reminder"]
            )
            await page.click("#fold")
            await page.set_viewport_size(dict(width=390, height=844))
            await page.click("#orb")
            await shot("07-reopen")
            assert await page.eval_on_selector(".railContent", "el=>el.scrollTop===0")
            await page.click("#dress")
            await page.get_by_text("上传素材包", exact=True).click()
            files = sorted(Path("web/linger-v11").glob("0[1-9]*.png"))
            async with page.expect_file_chooser() as chooser:
                await page.get_by_text("选择图片", exact=True).click()
            await (await chooser.value).set_files(files[1:7])
            await page.wait_for_selector(".lookButtons .primary:enabled")
            await shot("08-upload")
            await page.click(".lookButtons .primary")
            await page.wait_for_selector(".rasterActor", state="attached")
            if await page.is_visible("#orb"):
                await page.click("#orb")
            await shot("09-applied")
            await page.click("#dress")
            await page.get_by_label("从空白开始", exact=True).check()
            await shot("10-mode")
            await page.get_by_label("从空白开始", exact=True).uncheck()
            assert not errors, errors
            (out / "measurements.json").write_text(
                json.dumps(metrics, ensure_ascii=False, indent=2)
            )
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, Path(sys.argv[1])))
