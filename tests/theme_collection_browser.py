"""四款主题的真实切换、首屏、草稿和窄屏回归。"""

from pathlib import Path
import sys
import tempfile
from playwright.sync_api import expect, sync_playwright
from personal_memory_e2e import service


def check(root, out):
    with service(root) as client, sync_playwright() as pw:
        url = str(client.base_url).removesuffix("api/")
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(5000)
        page.route(
            "**/*",
            lambda r: r.continue_() if r.request.url.startswith(url) else r.abort(),
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.wait_for_selector("#tryReminder")
        page.fill("#chat textarea", "原来的草稿")
        colors = set()
        for width in (1360, 768, 390, 320):
            page.set_viewport_size(dict(width=width, height=844))
            page.evaluate('document.querySelector("#preferences").click()')
            for name in ("folio", "pine", "iris", "deco"):
                button = page.locator(f'#themeSamples [data-palette="{name}"]')
                button.click()
                expect(button).to_have_attribute("aria-pressed", "true")
                expect(page.locator("#theme")).to_have_value(name)
                assert page.evaluate('localStorage.getItem("linger.theme")') == name
                assert button.evaluate(
                    "b=>b.scrollWidth<=b.clientWidth+1 && b.offsetHeight<58"
                ), (width, name, button.bounding_box())
                page.click("#close")
                page.evaluate('document.querySelector("#conversation").scrollTop=0')
                expect(page.locator("#chat textarea")).to_have_value("原来的草稿")
                expect(page.locator("#quickMore")).to_be_in_viewport()
                assert page.locator("#chat").evaluate('el=>!!el.closest(".welcome")')
                assert (
                    page.locator(".skyLines")
                    .evaluate("el=>getComputedStyle(el).backgroundImage")
                    .endswith(f'/art/{name}.svg")')
                )
                assert page.locator(".skyLines").evaluate(
                    "el=>el.getBoundingClientRect().top >= 0"
                )
                page.wait_for_function(
                    """()=> {
                  const sample=document.createElement('span');
                  sample.style.color='var(--accent)'; document.body.append(sample);
                  const expected=getComputedStyle(sample).color; sample.remove();
                  return getComputedStyle(document.querySelector('#send')).backgroundColor === expected;
                }"""
                )
                colors.add(
                    page.locator("main").evaluate(
                        "el=>getComputedStyle(el).backgroundColor"
                    )
                )
                assert page.evaluate(
                    """()=>['html','body','main','#intro','#chat','#quickActions'].every(s=>{const n=document.querySelector(s);return n.scrollWidth<=n.clientWidth+1})"""
                ), (name, width)
                if out and width in (1360, 390):
                    out.mkdir(exist_ok=True, parents=True)
                    page.fill("#chat textarea", "")
                    page.evaluate("document.activeElement.blur()")
                    page.screenshot(
                        path=out / f"{name}-{width}.jpg",
                        quality=90,
                        animations="disabled",
                    )
                    page.fill("#chat textarea", "原来的草稿")
                page.evaluate('document.querySelector("#preferences").click()')
            page.select_option("#theme", "studio")
            expect(page.locator("#themeSamples [aria-pressed=true]")).to_have_count(0)
            page.click("#close")
            print(width, "OK", flush=True)
        assert len(colors) == 4, colors
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        check(Path(d), Path(sys.argv[1]) if len(sys.argv) > 1 else None)
