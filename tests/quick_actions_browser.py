"""核对首页快捷操作展开后仍可在原位收起。"""

import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from personal_memory_e2e import service


def check(root):
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(3000)
        page.goto(str(client.base_url).removesuffix("api/"))
        page.wait_for_selector("#today strong", state="attached")
        quick = page.locator("#quickActions")
        more = quick.get_by_role("button", name="更多", exact=True)
        close = quick.get_by_role("button", name="收起", exact=True)
        for theme in (
            "studio",
            "geek",
            "ink",
            "armor",
            "folio",
            "pine",
            "iris",
            "deco",
        ):
            page.evaluate(
                't=>{document.documentElement.dataset.theme=t;dispatchEvent(new Event("linger-theme"))}',
                theme,
            )
            for width in (1360, 768, 390, 320):
                page.set_viewport_size(dict(width=width, height=844))
                page.evaluate('document.querySelector("#conversation").scrollTop=0')
                more.scroll_into_view_if_needed()
                before = more.bounding_box()
                more.click()
                expect(close).to_be_visible()
                after = close.bounding_box()
                assert all(
                    abs(before[k] - after[k]) < 1 for k in ("x", "y", "width", "height")
                ), (theme, width, before, after)
                expect(close).to_have_attribute("aria-expanded", "true")
                for label in ("产物", "管理目标", "检索记忆", "找点灵感"):
                    button = quick.get_by_role("button", name=label, exact=True)
                    expect(button).to_be_in_viewport()
                    button.click(trial=True)
                page.mouse.click(
                    before["x"] + before["width"] / 2,
                    before["y"] + before["height"] / 2,
                )
                expect(more).to_be_visible()
                expect(quick.locator("button:visible")).to_have_count(3)
                more.focus()
                page.keyboard.press("Enter")
                page.keyboard.press("Tab")
                page.keyboard.press("Escape")
                expect(more).to_be_focused()
        more.click()
        page.click("#chat textarea")
        expect(more).to_be_visible()
        more.click()
        quick.get_by_role("button", name="检索记忆", exact=True).click()
        expect(page.locator("dialog[open] h2")).to_have_text("检索记忆")
        expect(more).to_have_attribute("aria-expanded", "false")
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder))
    print("quick actions OK")
