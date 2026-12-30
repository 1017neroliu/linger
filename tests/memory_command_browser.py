"""临时资料库中验证保存、跨会话查看和刷新，避免请求外部聊天模型。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from personal_memory_e2e import service


def check(root: Path) -> None:
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(7000)
        page.goto(str(client.base_url).removesuffix("api/"))
        page.wait_for_selector("#examples button")
        page.select_option("#provider", "offline")
        page.fill("#chat textarea", "/记住 偏好：合成周报先写结论")
        page.click("#send")
        page.wait_for_selector("#approval .primary")
        assert not client.get("notes").json()["USER.md"]
        page.click("#approval .primary")
        page.wait_for_selector("#new:enabled")
        assert "合成周报先写结论" in client.get("notes").json()["USER.md"]
        page.click("#new")
        page.select_option("#provider", "openai")
        page.click("#shortcuts")
        page.locator("article").get_by_text("查看记忆", exact=True).click()
        expect(page.locator("#chat textarea")).to_have_value("/记忆")
        with page.expect_request("**/api/chat") as req:
            page.click("#send")
        assert req.value.post_data_json["provider"] == "offline"
        for _ in range(2):
            expect(page.locator("#log .assistant").last).to_contain_text(
                "合成周报先写结论"
            )
            expect(page.locator("#provider")).to_have_value("openai")
            page.wait_for_selector("#new:enabled")
            page.reload()
        browser.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        check(Path(folder))
    print("memory command OK")
