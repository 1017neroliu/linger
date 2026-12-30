"""临时站点校验七天回看、开关和反馈。不连接外部站点。"""

import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

from personal_memory_e2e import service
from test_proactive import add, local


def check(root, screenshot=None):
    store = local(root)
    add(store, "表弟最近在找工作", time.time() - 1800)
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel="chrome", args=["--disable-background-networking"]
        )
        page = browser.new_page(viewport={"width": 1280, "height": 850})
        page.set_default_timeout(9000)
        base = str(client.base_url).removesuffix("api/")
        page.route(
            "**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(base)
                else route.abort()
            ),
        )
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(base)
        page.wait_for_selector("#today strong", state="attached")
        page.click("#inbox")
        page.get_by_role("button", name="建议回看", exact=True).click()
        switch = page.get_by_role("button", name="开启主动建议")
        expect(switch).to_be_disabled()
        expect(page.locator("dialog.page")).to_contain_text("表弟找工作")
        store.db.execute("UPDATE proactive_trial SET started=started-604801")
        page.locator("#close").click()
        page.click("#inbox")
        page.get_by_role("button", name="建议回看", exact=True).click()
        switch.click()
        expect(page.get_by_role("button", name="关闭主动建议")).to_be_enabled()
        page.set_viewport_size({"width": 360, "height": 780})
        if screenshot:
            page.screenshot(path=screenshot)
        assert page.locator("dialog.page").evaluate("(d)=>d.scrollWidth<=d.clientWidth")
        page.get_by_role("button", name="不要再提").click()
        page.get_by_role("button", name="恢复跟进").click()
        expect(page.locator("dialog.page")).to_contain_text("近七天没有可回看的建议")
        page.get_by_role("button", name="关闭主动建议").click()
        expect(switch).to_be_enabled()
        assert not errors, errors
        browser.close()
    store.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        import sys

        check(Path(directory), sys.argv[1] if len(sys.argv) > 1 else None)
