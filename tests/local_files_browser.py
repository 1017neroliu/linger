"""真实 Chrome 访问独立临时服务，全程使用临时目录和离线指令。"""

import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
from personal_memory_e2e import service


def check(root):
    folder = root / "资料 目录"
    folder.mkdir()
    for i in (1, 2):
        (folder / f"报告 {i}.md").write_text(f"# 周报\n本周交付 {i} 个版本")
    with service(root / "private") as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport=dict(width=1366, height=820))
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(str(client.base_url).removesuffix("api/"))
        page.wait_for_selector("#examples button")

        def settings():
            page.click("#preferences")
            page.click("[data-settings-group=data]")
            page.click("#localFiles")

        def send(confirm=True):
            page.click("#send")
            if confirm:
                page.click("#approval .primary")
            page.wait_for_selector("#new:enabled")

        settings()
        page.fill(".localFiles form input", str(folder))
        page.click(".localFiles button.primary")
        page.click("#dangerAccept")
        page.locator(".localFiles .profileCard").wait_for()
        page.reload()
        page.locator(".localFiles .profileCard").wait_for()
        page.locator(".localFiles .profileCard").get_by_text("浏览", exact=True).click()
        send()
        page.click(".filePicker summary")
        assert page.locator(".fileOptions input").count() == 2
        for box in page.locator(".fileOptions input").all():
            box.check()
        page.locator(".filePicker").get_by_text("对比", exact=True).click()
        send()
        page.wait_for_selector("#log .language-diff")
        page.fill("#chat textarea", "分析刚才的文件")
        send()
        assert "本机结构摘要" in page.locator("#log .assistant").last.inner_text()
        settings()
        page.locator(".profileCard").get_by_text("搜索", exact=True).click()
        page.fill(".localFiles > input", "本周交付")
        page.get_by_text("按正文找", exact=True).click()
        send()
        page.locator(".filePicker summary").last.click()
        page.set_viewport_size(dict(width=375, height=810))
        page.wait_for_timeout(300)
        assert page.evaluate(
            """()=>Array.from(document.querySelectorAll('.filePicker, #conversation, .fileOptions')).every(el=>el.scrollWidth<=el.clientWidth+1)"""
        )
        page.set_viewport_size(dict(width=1366, height=820))
        settings()
        page.get_by_text("撤销授权", exact=True).click()
        page.locator(".localFiles .profileCard").wait_for(state="detached")
        page.click("#close")
        page.fill("#chat textarea", "读取第1个")
        send(False)
        page.locator("#log .failureCard").filter(
            has_text="没有有效的文件列表"
        ).last.wait_for()
        page.click("#preferences")
        page.click("[data-settings-group=data]")
        page.uncheck("#quickReads")
        page.click("#close")
        page.fill("#chat textarea", f"/读取 「{folder}/报告 1.md」")
        page.click("#send")
        page.wait_for_selector("#approval .primary")
        page.click("#approval button:not(.primary)")
        page.wait_for_selector("#new:enabled")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
    print("Local files UI OK")
