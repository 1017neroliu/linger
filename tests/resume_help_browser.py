"""真实服务与 Chrome 验证多来源选择、未发送草稿和旧卡失效。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from personal_memory_e2e import service
from storage import Store


def check(root: Path) -> None:
    store = Store(root)
    try:
        store.db.execute("INSERT INTO sessions VALUES(1,'选购')")
        for name in ("A100", "B200"):
            store.add(1, "user", f"{name} 系列有什么推荐的")
            store.add(1, "assistant", "推荐 " + name)
    finally:
        store.db.close()
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(8000)
        url = str(client.base_url).removesuffix("api/")
        posts = []
        page.route(
            "**/*",
            lambda r: r.continue_() if r.request.url.startswith(url) else r.abort(),
        )
        page.on(
            "request",
            lambda req: posts.append(req.url) if req.method == "POST" else None,
        )
        page.goto(url)
        page.wait_for_function("typeof data !== 'undefined' && !!data?.sessions")
        page.evaluate("openSession(1)")
        page.select_option("#provider", "offline")
        box = page.locator("#chat textarea")
        for text in ("你可以访问前后端源码的", "那继续吧"):
            box.fill(text)
            page.click("#send")
            expect(page.locator("#send")).to_have_attribute("aria-label", "发送")
        card = page.locator("#log .helpCard").last
        first = card.get_by_role("button", name="消息 #2 · A100")
        second = card.get_by_role("button", name="消息 #4 · B200")
        expect(first).to_be_visible()
        expect(second).to_be_visible()
        first.click()
        expect(box).to_have_value("/搜索 A100 最新价格")
        box.fill("未发送草稿")
        page.once("dialog", lambda dialog: dialog.dismiss())
        second.click()
        expect(card).to_contain_text("保留当前草稿")
        expect(box).to_have_value("未发送草稿")
        box.fill("")
        second.click()
        expect(box).to_have_value("/搜索 B200 最新价格")
        # 模拟另一个标签页切换话题，旧卡不能再把候选写入输入框。
        client.post(
            "chat", json=dict(sid=1, text="你好", provider="offline", unified=True)
        ).raise_for_status()
        box.fill("")
        with page.expect_response(
            lambda r: r.url.endswith("/api/help/inspect")
        ) as response:
            first.click()
        assert response.value.status == 409
        expect(box).to_have_value("")
        assert sum(p.endswith("/api/chat") for p in posts) == 2
        assert not any(p.endswith("/api/decision") for p in posts)
        browser.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        check(Path(folder))
    print("resume help OK")
