import asyncio
import json
from urllib.parse import urlsplit

from playwright.async_api import Error, async_playwright

from tools import BingRedirect, webpage


def plan(url, steps):
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.port not in (None, 443)
        or "\\" in url
    ):
        raise ValueError("仅接受公网 HTTPS 页面")
    actions = json.loads(steps)
    if not isinstance(actions, list) or len(actions) > 6:
        raise ValueError("每轮最多 6 个页面操作")
    for step in actions:
        if (
            not isinstance(step, dict)
            or step.get("action") not in ("fill", "click", "extract")
            or not isinstance(step.get("selector"), str)
            or not step["selector"]
            or len(step["selector"]) > 180
            or ">>" in step["selector"]
        ):
            raise ValueError("需要 action 和 CSS selector")
        if step["action"] == "fill" and not isinstance(step.get("value"), str):
            raise ValueError("填写内容缺失")
    return actions


async def browse(url, steps, report, *, search_links=False):
    actions = plan(url, steps)
    origin = urlsplit(url).hostname
    outputs = []
    failure = None
    stage = "初始化浏览器"
    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.launch(channel="chrome", chromium_sandbox=True)
        except Error as exc:
            raise ValueError(
                "无法启动 Chrome，请检查 Google Chrome 安装和系统沙箱支持"
            ) from exc
        try:
            ctx = await browser.new_context(
                java_script_enabled=False,
                accept_downloads=False,
                service_workers="block",
            )
            page = await ctx.new_page()
            page.set_default_timeout(7000)

            async def intercept(route):
                nonlocal failure
                req = route.request
                if (
                    req.method != "GET"
                    or req.resource_type != "document"
                    or req.frame != page.main_frame
                    or urlsplit(req.url).hostname != origin
                ):
                    if req.resource_type == "document" and req.frame == page.main_frame:
                        failure = ValueError("只允许同站 GET 导航")
                    return await route.abort()
                try:
                    html = await asyncio.to_thread(webpage, req.url, raw=True)
                    await route.fulfill(
                        content_type="text/html; charset=utf-8",
                        body=html,
                        headers={
                            "Content-Security-Policy": "default-src 'none'; form-action 'self'; base-uri 'none'"
                        },
                    )
                except BingRedirect as exc:
                    # 正常结束首个导航，避免 Chrome 错误页与区域站导航竞争。
                    failure = exc
                    await route.fulfill(content_type="text/html", body="<html></html>")
                except ValueError as exc:
                    failure = exc
                    await route.abort()
                except Exception:
                    failure = ValueError("读取或解析网页失败")
                    await route.abort()

            await ctx.route("**/*", intercept)
            report("打开 " + url)
            stage = "打开 " + origin
            await page.goto(url, timeout=12000)
            if isinstance(failure, BingRedirect):
                # 不把重定向直接交给 Chrome。新导航再次经过域名、DNS 和公网地址检查。
                url = failure.url
                failure = None
                origin = "cn.bing.com"
                stage = "打开 " + origin
                report("Bing 区域跳转 · " + url)
                await page.goto(url, timeout=12000)
            if search_links:
                # 仅提取公开结果，不点击外链。后续读取仍经公网 HTTPS 校验。
                links = page.locator("li.b_algo h2 a[href]")
                return [
                    dict(title=await links.nth(i).inner_text(), url=await links.nth(i).get_attribute("href"))
                    for i in range(min(await links.count(), 5))
                ]
            for index, step in enumerate(actions, 1):
                action = step["action"]
                stage = f"第 {index} 步 {action} · {step['selector']}"
                report(f"{stage} · {page.url}")
                loc = page.locator("css=" + step["selector"])
                count = await loc.count()
                if not count:
                    raise ValueError(
                        stage + "：页面没有匹配元素，请检查选择器或页面是否需要脚本"
                    )
                if count > 1 and action != "extract":
                    raise ValueError(stage + f"：匹配到 {count} 个元素，请指定唯一元素")
                if action == "fill":
                    if not await loc.evaluate(
                        "e=>e.tagName==='INPUT' && ['text','search'].includes(e.type)"
                    ):
                        raise ValueError("仅允许填写文本搜索框")
                    await loc.fill(step["value"])
                elif action == "click":
                    if not await loc.evaluate(
                        "e=>e.target!=='_blank' && (e.matches('a[href]') || (e.type==='submit' && e.form && e.form.method==='get'))"
                    ):
                        raise ValueError("仅允许同站链接和 GET 搜索")
                    async with page.expect_navigation(
                        wait_until="domcontentloaded", timeout=12000
                    ):
                        await loc.click()
                else:
                    texts = await loc.all_inner_texts()
                    outputs.extend(texts[:3])
            report("当前页面 " + page.url)
            result = (
                "\n".join(outputs)
                if outputs
                else await page.locator("body").inner_text()
            )
            return page.url + "\n" + result[:4500]
        except Error as e:
            if failure is not None:
                raise ValueError(f"{stage}失败，{failure}") from e
            raise ValueError(
                f"{stage}失败，请检查选择器、元素可见性或页面加载时间"
            ) from e
        finally:
            await browser.close()
