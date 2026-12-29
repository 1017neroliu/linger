"""临时资料库及固定公开稿件测试，禁止联网抓取和真实桌面投递。"""

import tempfile
import time
from pathlib import Path
from playwright.sync_api import sync_playwright
from personal_memory_e2e import service
from test_news_watch import store_at, row, TITLE
from core import news_watch as news


def check(root):
    s = store_at(root)
    now = time.time()
    news.save(s, "settings", news.Settings(enabled=False).model_dump())
    news.save(
        s, "events", news.integrate([], [dict(row(), stamp=now - 60)], ["上海"], now)
    )
    news.save(
        s, "checks", {name: dict(time=now, count=1, error="") for name in news.SOURCES}
    )
    news.save(
        s,
        "boards",
        {
            "NodeSeek": [
                dict(
                    title="热帖示例",
                    url="https://www.nodeseek.com/post-321-1",
                    rank=1,
                    via="公开热帖频道",
                    seen=now,
                    posted=now,
                    replies=33,
                    views=100,
                    rise=0,
                )
            ],
            "微博热搜": [
                dict(
                    title="示例热搜",
                    url="https://s.weibo.com/weibo?q=example",
                    rank=2,
                    via="公开快照",
                    asof=now,
                    seen=now,
                    rise=12,
                )
            ],
        },
    )
    s.db.execute("UPDATE discovery_config SET enabled=0")
    s.db.close()
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        p = browser.new_page()
        p.set_default_timeout(5000)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(str(client.base_url).removesuffix("api/"))
        p.click("#news")
        p.get_by_text("平台热榜", exact=True).click()
        p.locator(".newsRow > a", has_text="示例热搜").wait_for()
        p.get_by_text("较上次上升 12 位", exact=True).wait_for()
        for platform in ("LINUX DO", "V2EX", "NodeSeek"):
            p.get_by_text(platform, exact=True).click()
        p.locator(".newsRow small", has_text="33 回复 · 100 浏览").wait_for()
        assert (
            p.locator(".newsRow > a").first.get_attribute("href")
            == "https://www.nodeseek.com/post-321-1"
        )
        p.get_by_text("B站热门", exact=True).click()
        p.get_by_text("为你推荐", exact=True).click()
        p.locator(".newsRow > a", has_text=TITLE).wait_for()
        p.locator(".newsRow summary").first.click()
        p.locator(".newsRow details a").first.wait_for()
        p.get_by_text("持续关注", exact=True).click()
        p.get_by_text("取消关注", exact=True).wait_for()
        p.get_by_text("已关注", exact=True).click()
        p.get_by_text("忽略", exact=True).click()
        p.locator(".newsRow").wait_for(state="detached")
        p.get_by_text("已忽略", exact=True).click()
        p.get_by_text("恢复", exact=True).click()
        p.locator(".newsRow").wait_for(state="detached")
        p.get_by_text("提醒设置", exact=True).click()
        p.locator(".newsDesk form input:not([type=checkbox])").fill("杭州、宁波")
        p.locator(".newsDesk form .primary").click()
        p.locator(".newsDesk > small", has_text="宁波").wait_for()
        p.reload()
        p.locator(".newsDesk").wait_for()
        p.set_viewport_size(dict(width=375, height=810))
        p.get_by_text("为你推荐", exact=True).click()
        p.locator(".newsRow > a").first.wait_for()
        assert p.evaluate(
            'document.querySelector("#inboxView").scrollWidth<=innerWidth'
        )
        p.evaluate('newsDesk.notify({content:"测试提醒"})')
        p.click("#newsToast")
        p.locator(".newsTabs button[aria-pressed=true]", has_text="实时热点").wait_for()
        state = client.get("news").raise_for_status().json()
        state["weibo_history"] = state["boards"].pop("微博热搜")
        state["weibo_history"][0]["asof"] = now - 12000
        p.route("**/api/news", lambda route: route.fulfill(json=state))
        p.reload()
        p.get_by_text("平台热榜", exact=True).click()
        p.get_by_text("微博热搜", exact=True).click()
        p.get_by_text("历史榜单，仅供回看", exact=False).wait_for()
        p.locator(".newsRow > a", has_text="示例热搜").wait_for()
        assert not p.get_by_text("较上次上升 12 位", exact=True).count()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
    print("news UI OK")
