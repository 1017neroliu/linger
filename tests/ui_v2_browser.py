"""只用临时服务、本机 Chrome 和合成数据，验证首页和只读组件。"""

import statistics
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from personal_memory_e2e import service


def benchmark(page, url):
    timings = []
    for _ in range(5):
        page.goto(url)
        page.wait_for_selector("#today strong", state="attached")
        timings.append(round(page.evaluate("performance.now()")))
    print("首页就绪 (ms)", timings, "中位数", statistics.median(timings), flush=True)
    print(
        "JS/CSS/HTML (bytes)",
        page.evaluate(
            r"""() => [...performance.getEntriesByType('resource'),...performance.getEntriesByType('navigation')].filter(r=>/\.(js|css)$/.test(r.name)||r.entryType==='navigation').reduce((n,r)=>n+r.decodedBodySize,0)"""
        ),
        flush=True,
    )


def shot(page, out, name):
    if out:
        out.mkdir(exist_ok=True, parents=True)
        with Image.open(BytesIO(page.screenshot(animations="disabled"))) as image:
            image.save(out / f"{name}.webp", quality=86)


def matrix(page, out, state):
    for theme in ["studio", "geek", "ink", "armor", "folio", "pine", "iris", "deco"]:
        for width in [320, 390, 768, 1360]:
            page.set_viewport_size({"width": width, "height": 844})
            page.evaluate(
                'theme=>{document.documentElement.dataset.theme=theme; window.dispatchEvent(new Event("linger-theme"));}',
                theme,
            )
            page.evaluate(
                """async()=>{await document.fonts.ready; await new Promise(requestAnimationFrame); document.querySelector('#conversation').scrollTop=0; await new Promise(requestAnimationFrame)}"""
            )
            name = f"{state}-{theme}-{width}"
            shot(page, out, name)
            overflow = page.evaluate(
                """()=> [...document.querySelectorAll('html,body,main,#intro,#conversation,#dailyHome,#chat,#todayReadOnly,.agendaCard,#resumeToday')].filter(n=>n.clientWidth && n.scrollWidth>n.clientWidth+1).map(n=>[n.id||n.tagName,n.scrollWidth,n.clientWidth])"""
            )
            assert not overflow, (name, overflow)
            assert page.is_visible("#todayReadOnly[data-v-app]"), name
            blocked = page.evaluate(
                """()=>[...document.querySelectorAll('#agendaLink,#tryReminder,#connectModel,#quickActions button,#send,#chat textarea')].filter(el=>{
              const r=el.getBoundingClientRect();
              return r.width && r.bottom<=innerHeight && !el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
            }).map(el=>el.id||el.innerText)"""
            )
            assert not blocked, (name, blocked)
            if width < 760:
                for selector in ["#send", "#voice", "#attach", "#agendaLink"]:
                    size = page.locator(selector).bounding_box()
                    assert min(size["width"], size["height"]) >= 44, (
                        name,
                        selector,
                        size,
                    )
                page.focus("#chat textarea")
                page.set_viewport_size({"width": width, "height": 430})
                page.wait_for_function(
                    """()=>{const r=document.querySelector('#chat textarea').getBoundingClientRect();return r.top>=0 && r.bottom<=innerHeight+1}"""
                )
                page.evaluate("document.activeElement.blur()")
    print(state, "八主题 × 四宽度通过", flush=True)


def check(root, out=None):
    with service(root) as client, sync_playwright() as pw:
        url = str(client.base_url).removesuffix("api/")
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(
            viewport={"width": 1360, "height": 844}, reduced_motion="reduce"
        )
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route(
            "**/*",
            lambda r: r.continue_() if r.request.url.startswith(url) else r.abort(),
        )
        benchmark(page, url)
        page.wait_for_selector("#todayReadOnly[data-v-app] .emptyState")
        assert page.is_visible("#dailyHome[data-state=first]")
        assert "自由对话待连接" in page.inner_text("#modelAvailability")
        matrix(page, out, "first")
        page.select_option("#provider", "openai")
        assert "未配置" in page.inner_text("#modelAvailability")
        checks = [
            dict(provider="ollama", capability="chat", stamp=time.time(), passed=False)
        ]
        page.route(
            "**/api/model-capabilities", lambda route: route.fulfill(json=checks)
        )
        page.select_option("#provider", "ollama")
        page.evaluate("readAvailability()")
        assert "不可达" in page.inner_text("#modelAvailability")
        checks[0]["passed"] = True
        page.evaluate("readAvailability()")
        assert "聊天可用 · 工具调用未验证" in page.inner_text("#modelAvailability")
        page.select_option("#provider", "offline")
        page.unroute("**/api/model-capabilities")
        page.focus("#tryReminder")
        page.keyboard.press("Enter")
        assert page.input_value("#chat textarea") == "20 分钟后提醒我休息"
        page.fill("#chat textarea", "明天9:30提醒我核对材料")
        page.click("#send")
        page.wait_for_selector("#approval .primary")
        assert "核对材料" in page.inner_text("#approval strong")
        assert "09:30" in page.inner_text("#approval")
        for theme, width in [
            ("studio", 1360),
            ("geek", 768),
            ("ink", 390),
            ("armor", 320),
            ("folio", 768),
            ("pine", 1360),
            ("iris", 320),
            ("deco", 390),
        ]:
            page.evaluate("theme=>document.documentElement.dataset.theme=theme", theme)
            page.set_viewport_size({"width": width, "height": 844})
            page.wait_for_function(
                """()=>document.querySelector('#approval').scrollWidth<=document.querySelector('#approval').clientWidth+1"""
            )
            shot(page, out, f"approval-{theme}-{width}")
        evidence = page.locator("#approval details").filter(
            has_text="核对依据、范围、费用与撤销限制"
        )
        evidence.locator("summary").first.focus()
        page.keyboard.press("Enter")
        assert "撤回" in evidence.inner_text()
        page.focus("#approval button:not(.primary)")
        page.keyboard.press("Enter")
        page.wait_for_function("()=>!controller")
        page.get_by_text("恢复草稿", exact=True).click()
        assert page.input_value("#chat textarea") == "明天9:30提醒我核对材料"
        assert not client.get("jobs").json()
        page.fill("#chat textarea", "")
        page.set_viewport_size({"width": 1360, "height": 844})
        page.click("#new")
        page.click("#navChoices summary")
        page.check("#pinGoals")
        page.check("#pinLibrary")
        page.evaluate(
            "localStorage['linger.navigation.v1']=JSON.stringify({since:Date.now()-8*86400000})"
        )
        page.reload()
        page.wait_for_selector("#goalLink")
        assert page.is_visible("#library")
        page.click("#navChoices summary")
        assert page.is_checked("#pinLibrary")
        page.click("#defaultNav")
        assert not page.is_visible("#goalLink") and not page.is_visible("#library")
        page.click("#navChoices summary")
        page.keyboard.press("Control+k")
        page.wait_for_selector("#searchSessions:focus")
        page.click("#inbox")
        page.wait_for_selector("#inboxView .drawerClose")
        page.keyboard.press("Escape")
        page.wait_for_selector("#inbox:focus")
        page.route("**/api/today", lambda r: r.abort())
        page.evaluate("daily.sync()")
        page.wait_for_selector("#agendaError")
        shot(page, out, "offline")
        page.unroute("**/api/today")
        page.click("#retryToday")
        page.wait_for_selector("#agendaError", state="hidden")
        sample = client.get("today").json()
        now = time.time()
        title = "演示材料 · " + "超长标题与项目名称ABC" * 30
        sample.update(
            reminders=[
                dict(text=title, status="等待中", due=now + 300),
                dict(text="核对关键数据", status="等待中", due=now + 600),
                dict(text="第三项", status="等待中", due=now + 900),
            ],
            goals=[dict(id=1, sid=1, title=title, step="等待材料")],
            pending_items=[dict(id=1, title="需要核对的记录")],
        )
        page.route("**/api/today", lambda r: r.fulfill(json=sample))
        page.evaluate("daily.sync()")
        assert "待处理" in page.inner_text("#resumeToday")
        sample["pending_items"] = []
        page.evaluate("daily.sync()")
        assert "即将到期" in page.inner_text("#resumeToday")
        for row in sample["reminders"]:
            row["due"] += 5400
        page.evaluate("daily.sync()")
        assert "继续上次的事" in page.inner_text("#resumeToday")
        assert page.locator("#todayReadOnly li").count() == 2
        assert title in page.inner_text("#todayReadOnly")
        assert not page.locator("#todayReadOnly button").count()
        page.click("#agendaLink")
        page.locator("article .sheet", has_text="第三项").wait_for()
        page.keyboard.press("Escape")
        page.wait_for_selector("#agendaLink:focus")
        matrix(page, out, "returning")
        sample["reminders"] = [dict(text="已执行事项", status="完成", due=now - 90)]
        page.evaluate("daily.sync()")
        assert "已触发" in page.inner_text("#todayReadOnly")
        assert "已执行事项" not in page.inner_text("#today")
        sample["reminders"][0]["text"] = "核对关键数据"
        page.click("#preferences")
        page.click('[data-settings-group="appearance"]')
        page.click("#switchLayout")
        page.wait_for_selector("#today strong", state="attached")
        assert page.is_hidden("#dailyHome")
        page.goto(url + "?layout=legacy")
        page.wait_for_selector("#today strong", state="attached")
        assert not page.is_visible("#dailyHome")
        assert not page.locator("#todayReadOnly[data-v-app]").count()
        assert "核对关键数据" in page.inner_text("#examples .dailyText")
        shot(page, out, "legacy")
        page.route("**/components/today.js", lambda r: r.abort())
        page.goto(url + "?layout=daily")
        page.wait_for_selector("#dailyHome[data-state=returning]")
        assert "核对关键数据" in page.inner_text("#agendaFallback")
        assert not errors, errors
        print("审批、草稿、固定、键盘、断网恢复、排序与回退通过", flush=True)
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder), Path(sys.argv[1]) if len(sys.argv) > 1 else None)
