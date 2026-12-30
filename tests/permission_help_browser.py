"""临时资料库验证设置定位、审批原因与浏览器持久化。"""

import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from personal_memory_e2e import service


def check(root):
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(6000)
        url = str(client.base_url).removesuffix("api/")
        page.route(
            "**/*",
            lambda r: r.continue_() if r.request.url.startswith(url) else r.abort(),
        )
        page.goto(url)
        page.wait_for_selector("#tryReminder")
        page.select_option("#provider", "offline")
        catalog = client.get("help/catalog")
        page.click("#menu")
        page.click("#preferences")
        page.fill("#helpSearch", "免确认")
        if catalog.status_code == 404:
            expect(page.locator("#helpResults")).to_contain_text("未提供功能目录")
        else:
            items = {row["id"]: row for row in catalog.raise_for_status().json()}
            quick = items["network.quick_reads"]
            assert quick["target"] == "quickReads"
            expect(page.locator("#helpResults")).to_contain_text(quick["path"])
            page.locator("#helpResults button").filter(has_text=quick["path"]).click()
            expect(page.locator("#quickReads")).to_be_focused()
        page.click("#close")

        def ask(text):
            page.fill("#chat textarea", text)
            page.click("#send")

        ask("以后这种弹窗是不是可以直接访问，不需要请求确认")
        switch = page.locator("#quickReads")
        if catalog.status_code == 404:
            page.locator("#log").get_by_text("查看联网确认设置", exact=True).click()
        else:
            page.locator("#log .helpCard button.primary").click()
        expect(switch).to_be_focused()
        expect(switch).to_be_checked()
        switch.uncheck()
        page.click("#close")
        ask("在哪里设置，找不到")
        expect(page.locator("#log .assistant").last).to_contain_text("未开启")
        ask("/搜索 往复式剃须刀")
        expect(page.locator("#approval")).to_contain_text("未开启")
        page.locator("#approval").get_by_text("查看联网确认设置", exact=True).click()
        expect(switch).not_to_be_checked()
        switch.check()
        page.click("#close")
        expect(page.locator("#approval").get_by_text("查看联网确认设置", exact=True)).to_be_focused()
        label = "拒绝" if catalog.status_code == 404 else "拒绝并继续离线回答"
        page.locator("#approval").get_by_text(label, exact=True).click()
        expect(page.locator("#approval")).to_be_hidden()
        page.reload()
        expect(switch).to_be_checked()
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder))
    print("permission help OK")
