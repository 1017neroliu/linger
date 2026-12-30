"""新资料库从首页示例创建相对提醒，在重启后核对原计划。"""

import time
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from personal_memory_e2e import service


def check(root):
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport=dict(width=390, height=844))
        page.set_default_timeout(10000)
        page.goto(str(client.base_url).removesuffix("api/"))
        page.click("#tryReminder")
        assert page.input_value("#chat textarea") == "20 分钟后提醒我休息"
        start = time.time()
        page.click("#send")
        expect(page.locator("#approval")).to_contain_text("休息")
        assert not client.get("jobs").json()
        page.click("#approval .primary")
        page.wait_for_function("()=>!controller")
        jobs = client.get("jobs").json()
        assert len(jobs) == 1 and jobs[0]["text"] == "休息"
        assert start + 1200 <= jobs[0]["due"] <= time.time() + 1200
        assert jobs[0]["status"] == "等待中"
        browser.close()
    with service(root) as client:
        assert client.get("jobs").json() == jobs
    print("首页相对提醒、明确批准、重启后唯一计划通过")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder))
