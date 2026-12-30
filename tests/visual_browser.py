"""临时资料库中的视觉回归。运行方式见 docs/verification/v14-ui.md。"""

import asyncio
import base64
import json
import random
import sys
import tempfile
from pathlib import Path
import uvicorn
from playwright.async_api import async_playwright
from app import create_app
from storage import Store, atomic


AUDIT = """() => {
 const canvas = document.createElement('canvas').getContext('2d',{willReadFrequently:true});
 const rgb = v=>{canvas.clearRect(0,0,1,1);canvas.fillStyle=v;canvas.fillRect(0,0,1,1);return [...canvas.getImageData(0,0,1,1).data]};
 const lum = c => c.slice(0,3).reduce((v,x,i)=> v+[.2126,.7152,.0722][i]*(x<=10?x/3294.6:((x/255+.055)/1.055)**2.4),0);
 const text=[],small=[];
 for(const e of document.querySelectorAll('body *')) {
  if(!e.checkVisibility({visibilityProperty:true}) || e.closest('svg,option,script,style,[hidden],[inert]'))continue;
  const r=e.getBoundingClientRect();if(!r.width||!r.height)continue;
  const name=e.id||e.className||e.tagName+e.innerText?.slice(0,8);
  if(e.matches('button') && Math.min(r.height,r.width)<39.99)small.push([name,r.width,r.height]);
  if(![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()) && !e.matches('input[placeholder],textarea[placeholder],select'))continue;
  let bg=[255,255,255];for(let a of [e,...(function*(){for(let a=e.parentElement;a;a=a.parentElement)yield a})()].reverse()){
   const c=rgb(getComputedStyle(a).backgroundColor);bg=bg.map((x,i)=>x+(c[i]-x)*c[3]/255);
  }
  const color=getComputedStyle(e,e.matches(':placeholder-shown')?'::placeholder':null).color;
  const x=lum(rgb(color)),y=lum(bg);text.push([name,+((Math.max(x,y)+.05)/(Math.min(x,y)+.05)).toFixed(3),color,bg.map(Math.round)]);
 }
 return {text,small};
}"""


async def samples(p, out):
    client = await p.context.new_cdp_session(p)
    await client.send("DOM.enable")
    await client.send("CSS.enable")
    doc = (await client.send("DOM.getDocument"))["root"]["nodeId"]

    async def crop(name, bounds, scale):
        data = await client.send(
            "Page.captureScreenshot",
            dict(format="png", clip={**bounds, "scale": scale}),
        )
        (out / (name + ".png")).write_bytes(base64.b64decode(data["data"]))

    stats = {}
    rng = random.Random(141017)
    names = await p.locator("button:visible svg.lineIcon").evaluate_all(
        "els=>[...new Set(els.map(e=>e.dataset.icon))]"
    )
    chosen = rng.sample(names, 10)
    for name in chosen + [n for n in ("send", "play", "stop") if n not in chosen]:
        if name == "fold":
            await p.click("#orb")
            await p.wait_for_timeout(400)
        if name == "stop":
            await p.evaluate("busy(true)")
            await p.wait_for_timeout(200)
        icon = p.locator(f'button:visible svg[data-icon="{name}"]').first
        bounds = await icon.bounding_box()
        button = await icon.locator("..").bounding_box()
        stats[name] = {
            "button": button,
            "svg": bounds,
            "stroke": await icon.evaluate("e=>getComputedStyle(e).strokeWidth"),
        }
        assert 0 <= button["x"] < 1440 and min(button["width"], button["height"]) >= 40
        await crop("icon-" + name, button, 5)
        if name == "fold":
            await p.click("#fold")
            await p.wait_for_timeout(400)
    await p.evaluate("busy(false)")
    await p.wait_for_timeout(220)
    for selector in rng.sample(
        [
            "#send",
            "#new",
            "#attach",
            "#voice",
            "#shortcuts",
            "#library",
            "#ideas",
            "#preferences",
            "#archives",
            "#provider",
        ],
        5,
    ):
        node = (
            await client.send("DOM.querySelector", dict(nodeId=doc, selector=selector))
        )["nodeId"]
        el = p.locator(selector)
        b = await el.bounding_box()
        rect = dict(
            x=b["x"] - 5, y=b["y"] - 5, width=b["width"] + 10, height=b["height"] + 10
        )
        for state, classes in [
            ("hover", ["hover"]),
            ("active", ["hover", "active"]),
            ("focus", ["focus", "focus-visible"]),
            ("disabled", []),
        ]:
            await client.send(
                "CSS.forcePseudoState", dict(nodeId=node, forcedPseudoClasses=classes)
            )
            await el.evaluate("(e,d)=>e.disabled=d", state == "disabled")
            await p.wait_for_timeout(200)
            await crop("state-" + selector[1:] + "-" + state, rect, 3)
        await el.evaluate("e=>e.disabled=false")
    await p.emulate_media(reduced_motion="reduce")
    stats["reduced_motion"] = await p.evaluate(
        """()=>[...document.querySelectorAll('button,select,input,textarea,#orb img')].filter(e=>getComputedStyle(e).transitionDuration!=='0s'||getComputedStyle(e).animationName!=='none').map(e=>e.id)"""
    )
    (out / "samples.json").write_text(json.dumps(stats, indent=2))
    assert not stats["reduced_motion"]


def seed(root):
    store = Store(root)
    for i, title in enumerate(
        [
            "周末的半日散步",
            "读书笔记 · 城市与建筑",
            "春天的旅行清单",
            "给阳台挑一盆植物",
        ],
        1,
    ):
        store.db.execute("INSERT INTO sessions VALUES(?,?)", (i, title))
    store.add(1, "user", "周六想去河边走走，帮我安排一个悠闲的下午。")
    store.add(
        1,
        "assistant",
        "可以沿着河岸慢慢走，把最好的光线留给傍晚。\n\n**下午三点**　从旧书店出发，顺路买一杯咖啡。\n\n**傍晚五点**　在桥边看日落，再沿河岸散步回家。",
    )
    store.notify(1, "提醒", "周六下午的河岸散步", "出发前记得带上耳机和相机。")
    store.notify(2, "任务", "整理好了本周的读书笔记", "三段摘录和一张阅读清单。")
    store.db.execute(
        "UPDATE activity_items SET announced=1,stamp='2026-12-16T15:30:00+08:00'"
    )
    import assistant_feed
    import studio

    items = [
        ("把 Linger 下一步打包成手机可确认的提示词", "整理这轮界面改造的待办，形成可以直接确认的下一步。"),
        ("Agent Cockpit 遗留问题", "列出还没处理完的问题，按影响范围排好顺序。"),
        ("五月天回流票，我能快速判断买不买", "对照演出时间、票价和预算，给出明确的判断依据。"),
        ("把你忘关的订阅取消", "从账单里找出重复扣费，整理一份取消清单。"),
    ]
    atomic(store.memory / "MEMORY.md", "\n".join(f"待办：{t}，{v}" for t, v in items) + "\n")
    for title, value in items:
        line = f"待办：{title}，{value}"
        key = studio.digest(assistant_feed.plain(store.clean(line)))
        store.db.execute(
            "INSERT INTO suggestions(source,title,value,topic,minutes,stamp) VALUES(?,?,?,?,?,0)",
            (key, title, value, title[:8], 8),
        )
    store.db.close()


async def check(root, out):
    seed(root)
    out.mkdir(exist_ok=True, parents=True)
    server = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        url = "http://127.0.0.1:" + str(server.servers[0].sockets[0].getsockname()[1])
        async with async_playwright() as w:
            browser = await w.chromium.launch(channel="chrome")
            metrics = {}
            audit = {}
            for width in (1440, 390):
                p = await browser.new_page(
                    viewport=dict(width=width, height=900 if width == 1440 else 844),
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                )
                p.set_default_timeout(6000)
                await p.add_init_script(
                    "localStorage.setItem('linger.last','1');localStorage.setItem('linger.theme','geek')"
                )
                await p.goto(url)
                await p.wait_for_selector("#log .assistant")
                await p.wait_for_selector("#today strong", state="attached")
                await p.evaluate("setMood('idle')")

                async def shot(name):
                    await p.wait_for_timeout(400)
                    key = f"{width}-{name}"
                    await p.screenshot(path=out / (key + ".png"), animations="disabled")
                    metrics[key] = await p.evaluate(
                        """()=>{const info={};for(const el of document.querySelectorAll('html,body,main,section,aside,dialog[open],#inboxView,#chat,#rail.shown .railContent,#log .assistant,#log .user,#chat button,#chat textarea,.replyActions,.replyActions button,.feedHead,.entry,#settingsIndex button,#settingsIndex select')){if(!el.clientWidth)continue;const r=el.getBoundingClientRect();const c=getComputedStyle(el);info[el.id||el.className||el.tagName+el.innerText.slice(0,7)]=[...[r.x,r.y,r.width,r.height].map(Math.round),el.scrollWidth-el.clientWidth,c.color,c.backgroundColor]};return info}"""
                    )
                    audit[key] = await p.evaluate(AUDIT)
                    print(key, flush=True)

                if await p.is_visible("#fold"):
                    await p.click("#fold")
                await shot("chat")
                await p.click("#orb")
                await shot("rail")
                await p.click("#fold")
                for name, selector in [
                    ("settings", "#settingsIndex"),
                    ("activity", ".entry"),
                ]:
                    await p.goto(url + "/#" + name)
                    await p.wait_for_selector(selector)
                    await shot(name)
                    await p.keyboard.press("Escape")
                await p.goto(url + "/#settings")
                await p.wait_for_selector("#settingsIndex")
                await p.click('[data-settings-group="models"]')
                await p.wait_for_selector('[data-panel="models"]:not([hidden])')
                await shot("settings-models")
                await p.click('[data-panel="models"] .settingsBack')
                await p.wait_for_selector(".settingsGroups")
                await p.keyboard.press("Escape")
                await p.goto(url + "/#ideas")
                await p.wait_for_selector(".allIdeas .idea")
                await shot("ideas")
                await p.keyboard.press("Escape")
                if out.name != "before":
                    for theme in ("ink", "armor"):
                        await p.evaluate(
                            't=>{const e=document.querySelector("#theme");e.value=t;e.dispatchEvent(new Event("change"))}',
                            theme,
                        )
                        await shot(theme)
                        for panel, selector in [
                            ("settings", "#settingsIndex"),
                            ("activity", ".entry"),
                        ]:
                            await p.goto(url + "/#" + panel)
                            await p.wait_for_selector(selector)
                            await shot(theme + "-" + panel)
                            await p.keyboard.press("Escape")
                        await p.click("#orb")
                        await shot(theme + "-rail")
                        await p.click("#fold")
                    if width == 390:
                        await p.set_viewport_size(dict(width=320, height=740))
                        await p.wait_for_timeout(300)
                        await p.screenshot(
                            path=out / "320-toolbar.png", animations="disabled"
                        )
                        positions = await p.locator("#chat button:visible").evaluate_all(
                            "els=>els.map(e=>e.getBoundingClientRect().y)"
                        )
                        assert max(positions) - min(positions) < 1, positions
                    if width == 1440:
                        await p.evaluate(
                            'document.querySelector("#theme").onchange({target:{value:"geek"}})'
                        )
                        await p.wait_for_timeout(400)
                        await samples(p, out)
                await p.close()
            (out / "audit.json").write_text(
                json.dumps(audit, indent=2, ensure_ascii=False)
            )
            (out / "layout.json").write_text(
                json.dumps(metrics, indent=2, ensure_ascii=False)
            )
            await browser.close()
            if out.name != "before":
                for key, page in audit.items():
                    assert not page["small"], (key, page["small"])
                    assert all(row[1] >= 4.5 for row in page["text"]), key
                    assert all(row[4] == 0 for row in metrics[key].values()), key
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, Path(sys.argv[1])))
