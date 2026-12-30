"""用独立服务和本机 Chrome 核对导航、失败恢复、草稿及重复提交。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from personal_memory_e2e import service


def check(root: Path) -> None:
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(
            viewport={"width": 1280, "height": 720}, reduced_motion="reduce"
        )
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        url = str(client.base_url).removesuffix("api/")
        page.goto(url)
        page.wait_for_selector("#dailyHome[data-state=first]")
        expect(page.locator("#quickMore")).to_be_in_viewport(ratio=1)
        assert page.evaluate(
            "document.querySelector('#chat').getBoundingClientRect().bottom <= document.querySelector('#dailyHome').getBoundingClientRect().top"
        )
        page.click(".railAgenda")
        expect(page.locator("#panelTitle")).to_have_text("今日日程")
        page.keyboard.press("Escape")
        expect(page.locator(".railAgenda")).to_be_focused()
        page.click("#archives")
        page.reload()
        expect(page.locator("#archives")).to_have_text("返回最近")
        page.click("#new")
        expect(page.locator("#archives")).to_have_text("已归档")
        page.click("#news")
        tabs = page.locator(".newsTabs")
        tabs.get_by_text("平台热榜", exact=True).click()
        tabs.get_by_text("V2EX", exact=True).click()
        page.reload()
        expect(tabs.locator("[aria-pressed=true]")).to_have_text(["平台热榜", "V2EX"])
        page.click("#inbox")
        page.locator(".inboxFilters").get_by_text("稍后", exact=True).click()
        page.reload()
        expect(page.locator(".inboxFilters [aria-pressed=true]")).to_have_text("稍后")
        expect(page.locator(".inboxList")).to_contain_text("暂无稍后事项")
        page.route("**/api/activity?*", lambda route: route.abort(), times=1)
        page.locator(".inboxFilters").get_by_text("已读", exact=True).click()
        page.locator(".inboxList").get_by_text("重新读取").click()
        expect(page.locator(".inboxList")).to_contain_text("暂无已读动态")
        page.click("#preferences")
        page.click('[data-settings-group="appearance"]')
        page.reload()
        page.click("#personal")
        expect(
            page.locator("article").get_by_text("定制形象", exact=True)
        ).to_have_count(1)
        choose = page.locator("article [name=scenePicture] + button")
        expect(choose).to_be_hidden()
        page.select_option("[name=sceneType]", "image")
        expect(choose).to_be_visible()
        page.click("#up")
        expect(page.locator("#personal")).to_be_visible()
        page.click("#close")
        page.click("#library")
        form = page.locator(".controls form")
        expect(form.locator("[name=provider]")).to_be_hidden()
        expect(form.locator("button.primary")).to_be_in_viewport(ratio=1)
        title = form.locator("[name=title]")
        title.fill("季度复盘")
        form.locator("[name=prompt]").fill("整理反馈")
        title.focus()
        page.evaluate(
            '() => { window.answer = confirmChange("清除草稿？", "取消后保留草稿"); }'
        )
        expect(page.locator("dialog[open]")).to_have_count(1)
        expect(page.locator("#dangerCancel")).to_be_focused()
        page.keyboard.press("Escape")
        expect(title).to_be_focused()
        expect(title).to_have_value("季度复盘")
        assert not page.evaluate("window.answer")
        posts = []
        page.on(
            "request",
            lambda req: posts.append(req.url)
            if req.url.endswith("/api/plans")
            else None,
        )
        form.evaluate("f => { f.requestSubmit(); f.requestSubmit(); }")
        page.locator(".draftRow strong").click()
        expect(page.locator(".draftPane")).to_contain_text("整理反馈")
        assert len(posts) == 1
        page.goto(url + "#library")
        page.locator(".draftRow").get_by_text("编辑正文", exact=True).click()
        expect(page.locator(".draftPane textarea").first).to_have_value("整理反馈")
        page.reload()
        expect(page.locator(".draftPane textarea").first).to_have_value("整理反馈")
        page.evaluate('openDiagramViewer("graph LR; A-->B")')
        expect(page.locator("dialog[open]")).to_have_count(1)
        expect(
            page.frame_locator("#diagramViewer iframe").locator("#plot svg")
        ).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".draftPane textarea").first).to_have_value("整理反馈")
        page.click("#close")
        page.select_option("#provider", "ollama")
        page.click("#library")
        method = page.locator(".controls [name=provider]")
        method.select_option("ollama")
        notice = page.locator(".controls").get_by_text("可能计费", exact=False)
        expect(notice).to_be_visible()
        method.select_option("offline")
        expect(notice).to_be_hidden()
        page.click("#close")
        page.select_option("#provider", "offline")
        page.fill("#chat textarea", "/时间")
        page.click("#send")
        page.wait_for_selector("#log .assistant .replyTools")
        page.wait_for_selector("#new:enabled")
        page.reload()
        expect(page.locator("#chatHeading")).to_have_text(
            page.locator("nav .current").inner_text()
        )
        for width, height in [
            (1440, 900),
            (1280, 720),
            (1024, 768),
            (768, 900),
            (390, 844),
        ]:
            page.set_viewport_size({"width": width, "height": height})
            bar = page.locator("#log .replyTools").last
            expect(bar.get_by_role("button", name="有帮助", exact=True)).to_be_visible()
            assert bar.evaluate(
                "bar=>bar.scrollWidth<=bar.clientWidth+1 && bar.offsetHeight<=44"
            )
            expect(page.locator("#send")).to_be_in_viewport(ratio=1)
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        check(Path(folder))
    print("UI audit OK")
