from pathlib import Path
import tempfile
from personal_memory_e2e import service
from playwright.sync_api import sync_playwright
from test_json_lines import BODY

with tempfile.TemporaryDirectory() as tmp, service(
    Path(tmp)
) as client, sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome")
    p = browser.new_page()
    p.set_default_timeout(6000)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(str(client.base_url).removesuffix("api/"))
    p.wait_for_selector("#examples button")
    p.set_input_files(
        "#attachInput",
        dict(
            name="记录.jsonl", mimeType="application/octet-stream", buffer=BODY.encode()
        ),
    )
    p.locator("#attachmentTray").get_by_text("预览", exact=True).click()
    p.locator("dialog code", has_text="翠鸟").wait_for()
    p.click("#close")
    p.fill("#chat textarea", "查看这里写了什么")
    p.click("#send")
    p.wait_for_selector("#new:enabled")
    p.locator("#log code", has_text="蓝鲸").wait_for()
    assert "2 条有效" in p.inner_text("#log")
    p.reload()
    p.locator(".userRow").get_by_text("预览", exact=True).click()
    p.locator("dialog code", has_text="蓝鲸").wait_for()
    assert not errors, errors
    browser.close()
    print("JSONL browser OK")
