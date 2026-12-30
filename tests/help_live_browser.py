"""使用合并后的实际目录、导航和状态接口，临时资料库，无浏览器站外访问。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from playwright.sync_api import sync_playwright, expect
from personal_memory_e2e import service
from self_help_browser import ITEMS


def check(root):
    with service(root) as client, sync_playwright() as pw:
        url = str(client.base_url).removesuffix("api/")
        catalog = {
            row["id"]: row
            for row in client.get("help/catalog").raise_for_status().json()
        }
        browser = pw.chromium.launch(channel="chrome")
        for width in (320, 390, 768, 1360):
            page = browser.new_page(
                viewport=dict(width=width, height=844), reduced_motion="reduce"
            )
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route(
                "**/*",
                lambda r: r.continue_() if r.request.url.startswith(url) else r.abort(),
            )
            page.goto(url)
            page.wait_for_selector("#today strong", state="attached")
            for key, _, target, selector in ITEMS:
                item = catalog[key]
                assert target == item["target"]
                page.evaluate('document.querySelector("#preferences").click()')
                page.fill("#helpSearch", item["aliases"][0])
                page.locator("#helpResults").get_by_text(
                    item["path"], exact=True
                ).click()
                expect(page.locator(selector).first).to_be_focused()
                expect(page.locator(selector).first).to_be_in_viewport()
                page.click("#close")
            assert not errors, errors
            print(width, "8 entries OK", flush=True)
            page.close()
        browser.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        check(Path(folder))
