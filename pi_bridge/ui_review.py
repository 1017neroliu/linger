"""隔离渲染已知页面的纯 CSS 候选。不加载 JS、账号、本机文件或网络资源。"""

import base64
from pathlib import Path
from playwright.async_api import async_playwright
from . import workspace

FILES = {Path("web/workspace.css"), Path("web/style.css"), Path("web/themes.css")}


async def render(folder):
    from bs4 import BeautifulSoup

    web = folder / "web"
    doc = BeautifulSoup((web / "index.html").read_text(), "html.parser")
    for tag in doc.select("script,iframe,link,object,embed,base"):
        tag.decompose()
    doc.html["data-theme"] = "geek"
    css = "\n".join(
        (web / name).read_text()
        for name in ("style.css", "themes.css", "workspace.css")
    )
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome")
        try:
            p = await browser.new_page(java_script_enabled=False, offline=True)
            await p.route("**/*", lambda route: route.abort())
            await p.set_content(str(doc))
            await p.evaluate(
                "css=>{const style=document.createElement('style');style.textContent=css;document.head.append(style)}",
                css,
            )
            frames = []
            for width, height in [(1180, 760), (360, 800)]:
                await p.set_viewport_size(dict(width=width, height=height))
                if not await p.evaluate(
                    """()=>document.documentElement.scrollWidth<=innerWidth && ['#send','#chat textarea'].every(s=>{const r=document.querySelector(s).getBoundingClientRect(); return r.width>0 && r.height>0 && r.top>=0 && r.bottom<=innerHeight+1 && r.left>=0 && r.right<=innerWidth+1})"""
                ):
                    raise ValueError("样式回归失败，页面溢出或输入控件不可用")
                image = await p.screenshot(
                    type="jpeg", quality=72, animations="disabled"
                )
                frames.append(
                    "data:image/jpeg;base64," + base64.b64encode(image).decode()
                )
            return frames
        finally:
            await browser.close()


async def publish(run, rel, old, new, verify):
    workspace.apply(run.root, rel, run.store.root, old, new)
    try:
        await verify()
    except BaseException:
        # 后续有人工修改时不可覆盖。
        workspace.apply(run.root, rel, run.store.root, new, old)
        run.store.audit(run.sid, "样式验证失败", "自动回滚 " + str(rel))
        raise
