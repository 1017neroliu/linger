"""在隔离服务中用 Chrome 验证偏好的跨视图同步。"""

from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from playwright.sync_api import sync_playwright

from personal_memory_e2e import service


def check(root, out):
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport=dict(width=1366, height=900))
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(str(client.base_url).removesuffix("api/"))
        page.wait_for_selector("#examples button")
        page.select_option("#provider", "offline")
        page.fill("#chat textarea", "以后技术分析先给结论")
        page.click("#send")
        page.click("#approval .primary")
        page.wait_for_selector("#new:enabled")
        page.evaluate("personal()")
        page.get_by_text("启用中的场景偏好 · 1 条", exact=True).click()
        page.get_by_text("#1 · 技术分析 · 先给结论", exact=True).wait_for()
        page.screenshot(path=out / "preferences.png")
        page.get_by_text("管理场景偏好", exact=True).click()
        page.get_by_text("停用", exact=True).click()
        page.get_by_text("重新启用", exact=True).wait_for()
        page.click("#close")
        page.fill("#chat textarea", "查看偏好列表")
        page.click("#send")
        page.locator("#log .assistant").filter(has_text="暂无启用的场景偏好").wait_for()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    out = Path(mkdtemp(prefix="linger-phase1-"))
    print(out, flush=True)
    with TemporaryDirectory() as temp:
        check(Path(temp), out)
