"""在临时站点模拟七天观察期，检查入口、伙伴栏和抽屉。"""

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from personal_memory_e2e import service
from ui_v2_browser import check as check_daily


def check(root: Path) -> None:
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1360, "height": 920})
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(str(client.base_url).removesuffix("api/"))
        page.wait_for_selector("#today strong", state="attached")
        assert page.is_hidden("#moreDestinations") and page.is_visible("#ideas")
        assert not page.locator("#today .idea").count()
        page.evaluate("""() => {
          const now = Date.now(), week = 7 * 86400000;
          localStorage.setItem('linger.navigation.v1', JSON.stringify({
            since: now - week, ideas: [now - week, now - 200, now - 100],
            library: [now - 300, now - 200, now - 100]
          }));
        }""")
        page.reload()
        page.wait_for_selector("#moreDestinations")
        assert page.is_visible("#library") and page.is_visible("#inbox")
        assert page.is_hidden("#ideas") and page.is_hidden("#news")
        page.wait_for_selector("#today strong", state="attached")
        page.click("#moreDestinations")
        page.click("#ideas")
        page.wait_for_selector(".destinations > #ideas")
        page.reload()
        page.wait_for_selector("#inboxView .ideaGeneration")
        assert (
            page.evaluate(
                "JSON.parse(localStorage['linger.navigation.v1']).ideas.length"
            )
            == 3
        )
        page.keyboard.press("Escape")
        page.wait_for_selector("#ideas:focus")
        page.route(
            "**/api/news",
            lambda route: route.fulfill(status=503, json={"detail": "暂时不可用"}),
        )
        page.click("#moreDestinations")
        page.click("#news")
        page.wait_for_selector('#news[title*="失败 1 次"]')
        page.click(".drawerClose")
        page.click("#library")
        page.wait_for_selector('#library[title*="成功 4 次"]')
        page.click("#close")
        for theme, width in [
            ("studio", 1360),
            ("geek", 360),
            ("ink", 320),
            ("armor", 390),
        ]:
            page.evaluate(
                "theme => document.documentElement.dataset.theme = theme", theme
            )
            page.set_viewport_size({"width": width, "height": 800})
            if width < 760:
                page.click("#menu")
            page.click("#inbox")
            page.wait_for_selector("#inboxView .drawerClose svg")
            assert page.evaluate("""() => {
              const view = document.querySelector('#inboxView');
              const close = view.querySelector('.drawerClose').getBoundingClientRect();
              return view.scrollWidth <= view.clientWidth + 1 && close.width >= 40 &&
                close.height >= 40 && close.right <= innerWidth;
            }"""), theme
            page.click(".drawerClose")
            page.wait_for_selector("#menu:focus" if width < 760 else "#inbox:focus")
        page.click("#orb")
        page.click("#menu")
        page.click("#inbox")
        page.keyboard.press("Escape")
        assert page.is_hidden("#inboxView") and page.is_visible("#rail.shown")
        page.keyboard.press("Escape")
        page.wait_for_selector("#orb")
        page.evaluate("localStorage['linger.navigation.v1']='invalid'")
        page.reload()
        page.wait_for_selector("#today strong", state="attached")
        assert page.is_hidden("#moreDestinations")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder))
    with tempfile.TemporaryDirectory() as folder:
        check_daily(Path(folder), Path(sys.argv[1]) if len(sys.argv) > 1 else None)
    print("phase 5 UI OK")
