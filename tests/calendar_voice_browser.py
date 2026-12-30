"""Chrome + 模拟 Web Speech 事件。仅验证交互，不测识别准确度。"""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright, expect
from personal_memory_e2e import service


def check():
    with TemporaryDirectory() as folder, service(
        Path(folder)
    ) as client, sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.add_init_script(
            """window.SpeechRecognition=class {
          start(){window.testSpeech=this; this.onstart()}
          stop(){this.onend()}
          result(s){this.onresult({results:[[{transcript:s}]]})}
        };"""
        )
        page.goto(str(client.base_url).split("/api")[0])
        page.wait_for_load_state("networkidle")
        confirmations = []

        def consent(dialog):
            confirmations.append(dialog.message)
            if "转写" in dialog.message:
                dialog.dismiss()
            else:
                dialog.accept()

        page.on("dialog", consent)
        page.locator("#voice").dispatch_event(
            "pointerdown", {"pointerId": 4, "button": 0}
        )
        page.wait_for_timeout(500)
        assert page.evaluate("!!window.testSpeech")
        page.evaluate("testSpeech.result('明天');testSpeech.result('明天给林先生写信')")
        page.locator("#voice").dispatch_event("pointerup", {"pointerId": 4})
        assert page.locator("#chat textarea").input_value() == "明天给林先生写信"
        page.locator("#chat textarea").fill("明天给李先生写信")
        assert page.evaluate("recorder === null")
        page.click("#send")
        assert (
            "李先生" in confirmations[-1]
            and page.input_value("#chat textarea") == "明天给李先生写信"
        )
        assert not page.evaluate("!!controller")
        page.click("#voice")
        page.evaluate("testSpeech.onerror({error:'not-allowed'});testSpeech.stop()")
        expect(page.locator("#speechStatus")).to_contain_text("继续打字")
        assert page.input_value("#chat textarea") == "明天给李先生写信"
        page.evaluate(
            """() => {
          window.stopped = 0;
          window.speechSynthesis.cancel=()=>window.stopped++;
          window.speechSynthesis.speak=()=>{};
          readAloud('测试朗读',document.createElement('button'));
        }"""
        )
        page.keyboard.press("Escape")
        assert page.evaluate("!reading && stopped===2 && !controller")
        page.locator("#calendarFile").set_input_files(
            dict(
                name="one.ics",
                mimeType="text/calendar",
                buffer=(
                    "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:a\nSUMMARY:验收会\nDTSTART;VALUE=DATE:"
                    + date.today().strftime("%Y%m%d")
                    + "\nEND:VEVENT\nEND:VCALENDAR"
                ).encode(),
            )
        )
        expect(page.locator("#calendarState")).to_contain_text("更新于")
        assert client.get("today").json()["calendar"]["events"][0]["title"] == "验收会"
        page.locator("#calendarDisconnect").dispatch_event("click")
        expect(page.locator("#calendarState")).to_contain_text("未连接")
        assert not client.get("today").json()["calendar"]["events"]
        browser.close()


if __name__ == "__main__":
    check()
    print("calendar & voice OK")
