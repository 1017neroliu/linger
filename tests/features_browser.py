"""四项新功能的隔离浏览器回归：多模型、附件、复制、赞踩反馈。

使用临时资料库与合成的 OpenAI profile，不触碰真实配置。
运行：PATH=<node>:$PATH PYTHONPATH=. .venv/bin/python tests/features_browser.py
"""

import asyncio
import sys
import tempfile
from pathlib import Path
import uvicorn
from playwright.async_api import async_playwright
import agent
from app import create_app
from storage import Store


AUDIT = """() => {
 const canvas = document.createElement('canvas').getContext('2d',{willReadFrequently:true});
 const rgb = v=>{canvas.clearRect(0,0,1,1);canvas.fillStyle=v;canvas.fillRect(0,0,1,1);return [...canvas.getImageData(0,0,1,1).data]};
 const lum = c => c.slice(0,3).reduce((v,x,i)=> v+[.2126,.7152,.0722][i]*(x<=10?x/3294.6:((x/255+.055)/1.055)**2.4),0);
 const text=[],small=[];
 for(const e of document.querySelectorAll('body *')) {
  if(!e.checkVisibility({visibilityProperty:true}) || e.closest('svg,option,script,style,[hidden],[inert]'))continue;
  const r=e.getBoundingClientRect();if(!r.width||!r.height)continue;
  const name=e.id||(typeof e.className==='string'?e.className:'')||e.tagName+e.innerText?.slice(0,8);
  if(e.matches('button') && Math.min(r.height,r.width)<39.99)small.push([name,r.width,r.height]);
  if(![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()) && !e.matches('input[placeholder],textarea[placeholder],select'))continue;
  let bg=[255,255,255];for(let a of [e,...(function*(){for(let a=e.parentElement;a;a=a.parentElement)yield a})()].reverse()){
   const c=rgb(getComputedStyle(a).backgroundColor);bg=bg.map((x,i)=>x+(c[i]-x)*c[3]/255);
  }
  const color=getComputedStyle(e,e.matches(':placeholder-shown')?'::placeholder':null).color;
  const x=lum(rgb(color)),y=lum(bg);text.push([name,+((Math.max(x,y)+.05)/(Math.min(x,y)+.05)).toFixed(3),color,bg.map(Math.round)]);
 }
 return {text,small};
}"""


PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`` \x00"
    b"\x00\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


async def check(root):
    app = create_app(root)
    store = Store(root)
    store.configure_profile("备用网关", "openai", "gpt-test", "synthetic-secret-123", "https://gateway.example/v1")
    store.db.close()

    calls = []

    async def fake(store, provider, messages, allow, **kw):
        calls.append((provider, messages))
        if isinstance(messages[-1]["content"], list):
            yield "text", "图像已收到"
        else:
            yield "text", "这是模型回答，用于测试复制与反馈。"

    agent.model = fake

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            context = await browser.new_context(
                viewport={"width": 1280, "height": 860},
                permissions=["clipboard-read", "clipboard-write"],
            )
            p = await context.new_page()
            p.set_default_timeout(8000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("dialog", lambda d: d.accept())
            await p.goto(url)
            await p.wait_for_selector("#examples button")
            async def check_profile_entry():
                await p.locator("dialog[open] .personal").wait_for()
                assert p.url.endswith("#settings/profile")
                await p.keyboard.press("Escape")
                await p.wait_for_selector("dialog[open]", state="hidden")

            await p.click("#topPortrait")
            await check_profile_entry()
            await p.locator(".chatTitle").press("Enter")
            await check_profile_entry()
            # 模型下拉应包含自定义 profile，并带 data-kind
            options = await p.locator("#provider option").evaluate_all(
                "els=>els.map(e=>[e.value,e.dataset.kind,e.textContent])"
            )
            vals = [o[0] for o in options]
            assert any(v.startswith("profile:") for v in vals), vals
            assert any(v == "openai" for v in vals) and "offline" in vals
            kind = await p.locator("#provider option[value^=profile]").get_attribute("data-kind")
            assert kind == "openai"
            # 设置 -> 模型：管理 UI 列表与切换
            await p.goto(url + "/#settings")
            await p.wait_for_selector(".settingsGroups")
            await p.click('[data-settings-group="models"]')
            await p.click("#config")
            await p.wait_for_selector(".modelManager .profileCard")
            assert "备用网关" in await p.inner_text(".modelManager")
            # 新增第二个模型（ollama）
            await p.fill("[name=profileName]", "本机模型")
            await p.select_option("[name=profileKind]", "ollama")
            await p.fill("[name=profileModel]", "qwen-test")
            await p.locator(".profileForm").get_by_text("添加模型", exact=True).click()
            await p.wait_for_function(
                "()=>document.querySelectorAll('.profileCard').length===2"
            )
            assert "本机模型" in await p.inner_text(".profileList")
            # 编辑：改名与模型，保存修改
            await p.locator(".profileCard").last.get_by_text("编辑", exact=True).click()
            await p.fill("[name=profileName]", "本机模型二")
            await p.fill("[name=profileModel]", "qwen-edit")
            await p.locator(".profileForm").get_by_text("保存修改", exact=True).click()
            await p.wait_for_function(
                "()=>document.querySelector('.profileList').innerText.includes('本机模型二')"
            )
            assert "qwen-edit" in await p.inner_text(".profileList")
            assert await p.locator(".profileCard").count() == 2
            # 新增临时模型后删除
            await p.fill("[name=profileName]", "临时模型")
            await p.select_option("[name=profileKind]", "ollama")
            await p.fill("[name=profileModel]", "temp-model")
            await p.locator(".profileForm").get_by_text("添加模型", exact=True).click()
            await p.wait_for_function(
                "()=>document.querySelectorAll('.profileCard').length===3"
            )
            await p.locator(".profileCard").last.get_by_text("删除", exact=True).click()
            await p.wait_for_function(
                "()=>document.querySelectorAll('.profileCard').length===2"
            )
            await p.locator(".profileCard").last.get_by_text("切换使用", exact=True).click()
            assert (await p.input_value("#provider")).startswith("profile:")
            assert "本机模型二" in await p.locator("#provider option:checked").inner_text()
            # 切回 OpenAI profile
            profile_value = [o[0] for o in options if o[0].startswith("profile:")][0]
            await p.select_option("#provider", profile_value)
            assert await p.evaluate("providerKind()") == "openai"
            # 附件：上传图片并发送，验证多模态与历史展示
            await p.set_input_files("#attachInput", files=[{"name": "dot.png", "mimeType": "image/png", "buffer": PNG}])
            await p.wait_for_selector("#attachmentTray .attachment.image")
            assert not await p.is_hidden("#attachmentTray")
            await p.fill("#chat textarea", "")
            await p.click("#send")
            await p.wait_for_selector("#log .assistant")
            await p.wait_for_function("()=>!document.querySelector('#new').disabled")
            last = calls[-1]
            assert last[0] == profile_value, last[0]
            assert isinstance(last[1][-1]["content"], list)
            assert last[1][-1]["content"][0]["type"] == "text"
            assert last[1][-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
            assert await p.locator("#log .attachments .attachment img").count() >= 1
            assert await p.locator("#attachmentTray").is_hidden()
            # 文本附件上传后可移除，且服务端删除记录
            await p.set_input_files("#attachInput", files=[{"name": "note.txt", "mimeType": "text/plain", "buffer": "本周计划：整理文稿".encode()}])
            await p.wait_for_selector("#attachmentTray .attachment")
            assert "note.txt" in await p.inner_text("#attachmentTray")
            await p.locator("#attachmentTray .attachmentRemove").click()
            await p.wait_for_function("()=>document.querySelector('#attachmentTray').hidden")
            # 复制 AI 输出
            reply = p.locator("#log .assistant").last
            icons = await reply.locator(".replyActions button").evaluate_all(
                "buttons => Object.fromEntries(buttons.map(b => [b.textContent.trim(), b.querySelector('svg')?.dataset.icon]))"
            )
            for label, icon in {
                "有帮助": "thumbUp",
                "没帮助": "thumbDown",
                "提炼为技能": "chatLook",
                "保存为产物并编辑": "save",
            }.items():
                assert icons.get(label) == icon, (label, icons)
            for label, hint in {"提炼为技能": "设置触发词", "保存为产物并编辑": "确认标题"}.items():
                button = reply.locator(".replyActions").get_by_text(label, exact=True)
                await button.hover()
                assert hint in await button.get_attribute("title")
            steps_hint = await p.evaluate(r"""() => {
                const el = document.createElement('div');
                replyActions(el, '1. 准备\n2. 执行', 0);
                return el.querySelector('[data-icon="chatLook"]').closest('button').title;
            }""")
            assert "这些步骤" in steps_hint and "设置触发词" in steps_hint
            await reply.locator(".replyActions").get_by_text("复制", exact=True).click()
            copied = await p.evaluate("navigator.clipboard.readText()")
            assert "图像已收到" in copied, copied
            assert await reply.locator(".replyActions").get_by_text("已复制", exact=True).count() == 1
            # 点踩 -> 填原因 -> 保存反馈
            await reply.locator(".replyActions").get_by_text("没帮助", exact=True).click()
            box = p.locator(".feedbackReason").last
            await box.wait_for(state="visible")
            await box.locator("textarea").fill("太短")
            await box.get_by_text("保存反馈", exact=True).click()
            await p.wait_for_function(
                "()=>document.querySelector('.feedbackReason')?.hidden===true"
            )
            assert (
                await reply.locator('.replyActions [data-feedback="-1"]').get_attribute("aria-pressed")
                == "true"
            )
            user_text = (Path(root) / "memory" / "USER.md").read_text(encoding="utf8")
            assert "不满意：太短" in user_text
            # 切换模型时前端提示上下文与记忆保留（不写入消息表）
            await p.select_option("#provider", "offline")
            notice = p.locator("#log .notice").last
            await notice.wait_for()
            assert "不调用模型，历史与记忆保留在本机" in await notice.inner_text()
            await p.fill("#chat textarea", "/帮助")
            await p.click("#send")
            await p.wait_for_function("()=>!document.querySelector('#new').disabled")
            # 用户消息有复制按钮
            assert await p.locator("#log .userRow .userActions button").count() >= 1
            await p.locator("#log .userRow .userActions button").last.click()
            user_copied = await p.evaluate("navigator.clipboard.readText()")
            assert "/帮助" in user_copied
            # 刷新页面检查反馈回显
            await p.reload()
            await p.wait_for_selector("#log .assistant")
            await p.wait_for_selector("#new:enabled")
            history = await p.evaluate("()=>api('history/1')")
            rated = [m for m in history if m.get("feedback")]
            assert rated and rated[0]["feedback"]["rating"] == -1
            assert rated[0]["feedback"]["reason"] == "太短"
            replies = [m for m in history if m["role"] == "assistant"]
            assert [m.get("provider") for m in replies] == [profile_value, "offline"]
            assert replies[0]["model"] == "备用网关 · gpt-test"
            assert replies[1]["model"] == "离线回答"
            # 多模型会话显示模型来源标签
            sources = await p.locator("#log .modelSource").all_inner_texts()
            assert sources == ["由 备用网关 · gpt-test 生成", "由 离线回答 生成"], sources
            # 再次切换触发提示，供主题对比度审计覆盖
            await p.select_option("#provider", profile_value)
            notice = p.locator("#log .notice").last
            await notice.wait_for()
            assert "上下文与记忆继续保留" in await notice.inner_text()
            async def audit(tag):
                # 等主题颜色过渡结束，避免慢帧下采到中间色。
                await p.evaluate("""async () => {
                    await new Promise(requestAnimationFrame);
                    await Promise.allSettled(document.getAnimations()
                        .filter(a => a instanceof CSSTransition)
                        .map(a => a.finished));
                }""")
                result = await p.evaluate(AUDIT)
                overflow = await p.evaluate(
                    "()=>[...document.querySelectorAll('html,body,#app,#log,.modelManager,.profileCard,.attachments,.feedbackReason,.userRow,.notice,.modelSource')].filter(e=>e.clientWidth&&e.scrollWidth>e.clientWidth+1).map(e=>[e.id||e.className,e.scrollWidth-e.clientWidth])"
                )
                assert not result["small"], (tag, result["small"])
                bad = [r for r in result["text"] if r[1] < 4.5]
                assert not bad, (tag, bad[:5])
                assert not overflow, (tag, overflow)
                print("AUDIT OK", tag, flush=True)

            for theme in ("geek", "ink", "armor"):
                await p.evaluate(
                    "t=>{const e=document.querySelector('#theme');e.value=t;e.dispatchEvent(new Event('change'))}",
                    theme,
                )
                await audit(f"chat-{theme}")
            # 设置 -> 多模型管理面板审计
            await p.goto(url + "/#settings")
            await p.wait_for_selector(".settingsGroups")
            await p.click('[data-settings-group="models"]')
            await p.click("#config")
            await p.wait_for_selector(".modelManager .profileCard")
            for theme in ("geek", "ink", "armor"):
                await p.evaluate(
                    "t=>{const e=document.querySelector('#theme');e.value=t;e.dispatchEvent(new Event('change'))}",
                    theme,
                )
                await audit(f"models-{theme}")
            await p.keyboard.press("Escape")
            await p.wait_for_timeout(300)
            await p.set_viewport_size({"width": 390, "height": 844})
            await p.wait_for_timeout(300)
            await audit("chat-390")
            await p.locator(".chatTitle").click(position={"x": 48, "y": 20})
            await check_profile_entry()
            await p.goto(url + "/#settings")
            await p.wait_for_selector(".settingsGroups")
            await p.click('[data-settings-group="models"]')
            await p.click("#config")
            await p.wait_for_selector(".modelManager .profileCard")
            await p.evaluate(
                "()=>{const e=document.querySelector('#theme');e.value='geek';e.dispatchEvent(new Event('change'))}"
            )
            await audit("models-390")
            await p.keyboard.press("Escape")
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root))
    print("features browser OK")
