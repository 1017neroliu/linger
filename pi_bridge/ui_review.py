"""隔离预览 CSS，使用真实页面结构和合成的聊天、审批状态。"""

import base64
from io import BytesIO
from pathlib import Path
from playwright.async_api import async_playwright
from . import workspace

FILES = {
    Path("web") / name
    for name in (
        "feed.css",
        "style.css",
        "armor.css",
        "themes.css",
        "portrait.css",
        "workspace.css",
        "studio-layout.css",
    )
}
INPUTS = FILES | {Path("web/index.html")}
VIEWS = [(1180, 760), (360, 800)]
THEMES = ("studio", "geek")


def equivalent(first, second):
    """限制无损截图的渲染取整误差，禁止以平均值掩盖局部控件变化。"""
    from PIL import Image, ImageChops, ImageStat

    if len(first) != len(second):
        return False
    prefix = "data:image/png;base64,"
    for a, b in zip(first, second):
        if a == b:
            continue
        if not a.startswith(prefix) or not b.startswith(prefix):
            return False
        with Image.open(
            BytesIO(base64.b64decode(a[len(prefix) :]))
        ) as left, Image.open(BytesIO(base64.b64decode(b[len(prefix) :]))) as right:
            if left.size != right.size:
                return False
            diff = ImageChops.difference(left.convert("RGB"), right.convert("RGB"))
            if (
                any(high > 2 for _, high in diff.getextrema())
                or max(ImageStat.Stat(diff).mean) > 0.005
            ):
                return False
    return True


async def render(folder):
    from bs4 import BeautifulSoup

    doc = BeautifulSoup((folder / "web/index.html").read_text(), "html.parser")
    sheets = []
    for link in doc.select("link[rel=stylesheet]"):
        rel = Path("web") / link["href"].lstrip("/")
        if rel in FILES:
            sheets.append((folder / rel).read_text())
    for tag in doc.select("script,iframe,link,object,embed,base"):
        tag.decompose()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel="chrome", args=["--disable-gpu", "--disable-threaded-scrolling"]
        )
        try:
            p = await browser.new_page(
                java_script_enabled=False, offline=True, reduced_motion="reduce"
            )
            await p.route("**/*", lambda route: route.abort())
            await p.set_content(str(doc))
            await p.evaluate(
                """sheets=>{
              for (const css of sheets) {
                const style=document.createElement('style');style.textContent=css;document.head.append(style);
              }
              // 固定过渡和滚动条的淡入淡出，保留滚动能力和命中测试。
              const freeze=document.createElement('style');
              freeze.textContent='*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important;caret-color:transparent!important}:root[data-theme] .chatStatus{scrollbar-width:none!important}';
              document.head.append(freeze);
              document.querySelector('#intro').hidden=true;
              document.querySelector('#log').innerHTML='<div class="user">请核对本周进度。</div><div class="assistant" data-name="灵儿">计划已整理，请核对下一步。</div>';
              document.querySelector('#approval').innerHTML='<strong>本次只读路径检查</strong><button>拒绝</button><button class="primary">确认一次</button>';
              document.querySelector('#send').textContent='↑';
            }""",
                sheets,
            )
            frames = []
            for theme in THEMES:
                await p.evaluate("t=>document.documentElement.dataset.theme=t", theme)
                for width, height in VIEWS:
                    await p.set_viewport_size(dict(width=width, height=height))
                    for scene in ("home", "chat", "approval"):
                        issue = await p.evaluate(
                            """scene=>{
                          const active=scene==='approval';
                          document.querySelector('#intro').hidden=scene!=='home';
                          document.querySelector('#log').hidden=scene==='home';
                          document.querySelector('#approval').hidden=!active;
                          for(const el of document.querySelectorAll('body,main,#conversation,#log,#approval')) el.scrollTop=0;
                          if (document.documentElement.scrollWidth>innerWidth+1) return '横向溢出';
                          const items=['#send','#chat textarea'];
                          if (active) items.push('#approval button','#approval .primary');
                          for(const sel of items){
                            const node=document.querySelector(sel), r=node.getBoundingClientRect();
                            const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                            if (r.width<16||r.height<16||r.top<0||r.bottom>innerHeight+1||r.left<0||r.right>innerWidth+1||!node.contains(hit)) return sel;
                            for(let el=node;el;el=el.parentElement) if (Number(getComputedStyle(el).opacity)<0.2) return sel;
                          }
                          return '';
                        }""",
                            scene,
                        )
                        if issue:
                            raise ValueError(
                                f"样式回归失败，{theme} {width}px 控件不可用或页面溢出：{issue}"
                            )
                        if scene == "chat":
                            continue
                        image = await p.screenshot(
                            type="png", animations="disabled"
                        )
                        frames.append(
                            "data:image/png;base64," + base64.b64encode(image).decode()
                        )
            return frames
        finally:
            await browser.close()


async def publish(run, rel, old, new, verify):
    workspace.apply(run.root, rel, run.store.root, old, new)
    try:
        await verify()
    except BaseException:
        workspace.apply(run.root, rel, run.store.root, new, old)
        run.store.audit(run.sid, "样式验证失败", "自动回滚 " + str(rel))
        raise
