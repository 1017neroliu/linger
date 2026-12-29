"""使用临时数据根、真实页面和 Chrome 剪贴板接口验证分块复制。"""

import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
from personal_memory_e2e import service


def check(root):
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(permissions=["clipboard-read", "clipboard-write"])
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(str(client.base_url).removesuffix("api/"))
        page.wait_for_selector("#examples button")
        page.evaluate('document.querySelector("#intro").hidden=true')
        code = 'def answer():\n    return "你好 <world>"'
        table = "| 名称 | 数据 |\n| --- | --- |\n| **测试** | $x^2$ |"
        source = f"# 报告\n\n```python\n{code}\n```\n\n```\n第二段\n```\n\n{table}"

        def render(text):
            page.evaluate('s=>{log.replaceChildren();message("assistant",s)}', text)

        def copy(button, expected):
            button.click()
            page.wait_for_function(
                '()=>document.querySelector("[data-copy-state=done]")'
            )
            assert page.evaluate("navigator.clipboard.readText()") == expected
            assert button.inner_text() == "已复制"
            assert button.locator("svg").count() == 1

        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 840})
            render(source)
            buttons = page.locator("#log .blockTools button")
            assert buttons.count() == 5
            for i, expected in enumerate(
                [source, code, "第二段", "名称\t数据\n测试\t$x^2$", table]
            ):
                copy(buttons.nth(i), expected)
            assert page.evaluate(
                """()=>[...document.querySelectorAll('#log,.blockTools,.copyBlock')].every(e=>e.scrollWidth<=e.clientWidth+1)"""
            )
        render("```markdown\n## 计划\n- **周报**\n```")
        copy(page.locator(".documentTools button"), "## 计划\n- **周报**")
        render("```md\n# 甲\n```\n\n```text\n乙\n```")
        assert page.locator(".copyBlock").count() == 2
        copy(page.locator(".copyBlock button").first, "# 甲")
        copy(page.locator(".copyBlock button").first, "# 甲")
        page.wait_for_timeout(1600)
        assert page.locator(".copyBlock button").first.inner_text() == "复制"
        page.evaluate(
            """()=>{log.replaceChildren();window.draftReply=streamReply();draftReply.append("```text\\n流式片段")}"""
        )
        copy(page.locator(".copyBlock button"), "流式片段")
        page.evaluate("""()=>{draftReply.append("完成\\n```");draftReply.finish()}""")
        copy(page.locator(".copyBlock button"), "流式片段完成")
        render("```mermaid\ngraph TD; A-->B\n```")
        copy(page.locator(".copyBlock .blockTools button"), "graph TD; A-->B")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        check(Path(root))
    print("Markdown copy OK")
