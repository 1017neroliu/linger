"""独立临时资料库，验证配置确认、深链恢复和窄屏。"""
import asyncio
import json
from pathlib import Path
import sys
import tempfile

from playwright.async_api import async_playwright
import uvicorn

from app import create_app
from storage import Store


async def check(root, out):
    out.mkdir(exist_ok=True, parents=True)
    store = Store(root)
    store.db.execute("INSERT INTO sessions VALUES(1,'[test] 演示记录')")
    store.add(1, 'user', '演示对话标题')
    store.add(1, 'assistant', '今天可以从一件小事开始。')
    store.configure('openai','demo','temporary-key-for-testing')
    store.audit(1,'time','完成')
    store.audit(1,'search','完成')
    store.db.close()
    app = create_app(root)
    seed = Store(root)
    seed.db.execute("INSERT INTO jobs(sid,kind,text,provider,target,due,cron,quiet,status) VALUES(1,'agent','整理会议记录','ollama','',0,'',0,'完成')")
    seed.db.close()
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=0, log_level='error'))
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        base = 'http://127.0.0.1:' + str(server.servers[0].sockets[0].getsockname()[1])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel='chrome')
            p = await browser.new_page(viewport={'width': 1360, 'height': 900})
            p.set_default_timeout(6000)
            errors, posts, dialogs = [], [], []
            stats = {}
            p.on('pageerror', lambda e: errors.append(str(e)))
            p.on('request', lambda req: posts.append(req.url) if req.method == 'POST' else None)

            async def shot(name):
                await p.wait_for_timeout(200)
                await p.screenshot(path=out / f'{name}.png')

            async def prompt(button, accept=False):
                await button.click()
                await p.wait_for_selector('#dangerConfirm[open]')
                dialogs.append(await p.inner_text('#dangerDetail'))
                await shot(f'confirm-{len(dialogs)}')
                await p.click('#dangerAccept' if accept else '#dangerCancel')

            def button(label):
                return p.get_by_role('button', name=label, exact=True).first

            async def route(page, selector, name):
                await p.goto(base + '/#' + page)
                await p.wait_for_selector(selector)
                await shot(name + '-before')
                await p.reload()
                await p.wait_for_selector(selector)
                assert p.url.endswith('#' + page)
                await shot(name + '-reload')
                stats[name] = page

            await route('settings/images', '[name=cfAccount]', '01-config')
            account = p.locator('[name=cfAccount]')
            model = p.locator('[name=cfModel]')
            await account.fill('f' * 32)
            await p.fill('[name=cfToken]', 'synthetic-test-only')
            await button('查看新输入的密钥').click()
            assert await p.input_value('#cfToken')=='synthetic-test-only' and await p.get_attribute('#cfToken','type')=='text'
            await button('隐藏新输入的密钥').click()
            assert await p.get_attribute('#cfToken','type')=='password'
            await model.select_option('schnell')
            await button('保存生图设置').click()
            await p.locator('.imageSettings [role=status]', has_text='已保存').wait_for()
            await p.reload()
            await account.wait_for()
            assert await account.get_attribute('type') == 'password'
            assert await model.input_value() == 'schnell'
            await shot('02-masked')
            await button('查看账户编号').click()
            assert await account.get_attribute('type') == 'text' and await account.input_value() == 'f'*32
            await button('隐藏账户编号').click()
            assert await account.get_attribute('type') == 'password'
            key = Path(root) / 'workers.enc'
            before = key.read_bytes()
            posts.clear()
            await prompt(button('清除配置'))
            assert key.read_bytes() == before and not any(x.endswith('/character/settings') for x in posts)
            stats['cancel_posts'] = 0
            await prompt(button('清除配置'), True)
            await p.locator('.imageSettings [role=status]', has_text='请重新填写').wait_for()
            assert not key.exists() and not await account.input_value()
            assert await button('清除配置').is_disabled()
            await shot('03-cleared')
            await route('settings/models', '#probe', '04-models')
            await p.select_option('article [name=provider]', 'openai')
            fingerprint=await p.inner_text('#fingerprint')
            assert 'SHA-256' in fingerprint
            await p.check('[name=forget]')
            assert await p.is_visible('.keyWarning')
            await shot('04-warning')
            posts.clear()
            await prompt(p.locator('article form .primary'))
            assert not any(x.endswith('/config') for x in posts)
            await p.reload()
            await p.select_option('article [name=provider]','openai')
            assert await p.inner_text('#fingerprint')==fingerprint
            await p.check('[name=forget]')
            await prompt(p.locator('article form .primary'),True)
            await p.wait_for_selector('dialog.page',state='hidden')
            assert await p.evaluate("async()=>!(await api('home')).settings.find(x=>x.provider==='openai').fingerprint")
            stats['modelKey']='取消后指纹不变，确认后已删除'
            await route('settings/history','.auditRow','04-audit')
            assert {'搜索网页','查询时间','云端模型'} <= set(await p.locator('.auditRow strong').all_inner_texts())
            await p.click('#close')
            await route('activity/tasks','#taskRows .row','04-tasks')
            assert '本机模型 · 完成' in await p.inner_text('#taskRows')
            await p.click('#close')
            await route('activity/people', '[name=person]', '04-relations')
            await p.fill('[name=person]', '小李')
            await p.fill('[name=link]', '加入')
            await p.fill('[name=other]', '读书会')
            await button('保存关系').click()
            await button('移除').wait_for()
            posts.clear()
            await prompt(button('移除'))
            assert not any(x.endswith('/remove') for x in posts)
            await p.reload()
            await button('移除').wait_for()
            await prompt(button('移除'), True)
            await button('移除').wait_for(state='detached')
            await p.click('#close')
            await p.click('nav .sessionItem button')
            await p.wait_for_selector('#log .assistant')
            await p.click('.avatarMenu summary')
            await p.click('#dress')
            await p.fill('#chat textarea', '演示对话标题')
            assert not await p.input_value('#lookText')
            await p.click('#chatLook')
            await p.click('#cleanTests')
            archive = button('归档所选')
            assert await archive.is_disabled()
            await shot('05-disabled')
            await p.check('.archiveChoices input')
            assert not await archive.is_disabled() and not await p.inner_text('.archiveStatus')
            await shot('05-selected')
            await p.uncheck('.archiveChoices input')
            assert await archive.is_disabled()
            await p.click('#close')
            for width in [390, 320]:
                await p.set_viewport_size({'width':width, 'height': 844 if width==390 else 680})
                await p.click('#menu')
                await shot(f'06-menu-{width}')
                coords = await p.locator('.destinations button:visible').evaluate_all('''els=>els.map(el=>{
                  const icon=el.querySelector('svg').getBoundingClientRect();
                  const range=document.createRange(); range.selectNodeContents(Array.from(el.childNodes).find(n=>n.nodeType===3 && n.textContent.trim()));
                  const text=range.getBoundingClientRect();return [icon.x,text.x,Math.abs(text.y+text.height/2-icon.y-icon.height/2)]})''')
                assert len({x[0] for x in coords}) == len({x[1] for x in coords}) == 1, coords
                assert max(x[2] for x in coords) <= 2, coords
                stats[f'nav-{width}'] = coords
                await p.click('#hide')
                await shot(f'07-chat-{width}')
                await p.click('.chatTitle')
                await p.locator('article').get_by_text('定制形象', exact=True).click()
                await button('上传素材包').click()
                await shot(f'08-upload-{width}')
                for page, selector in [('settings/images','[name=cfModel]'),('library','.studioBody form'),('activity/watch','[name=source]'),('ideas','.allIdeas')]:
                    await route(page, selector, f'09-{page.replace("/","-")}-{width}')
                    overflow = await p.evaluate('''()=>[...document.querySelectorAll('html,body,header,main,dialog[open],#inboxView,#chat,section')].filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>[el.tagName,el.scrollWidth,el.clientWidth])''')
                    assert not overflow, overflow
                    await p.keyboard.press('Escape')
            for width in [1440,820,390,320]:
                await p.set_viewport_size({'width':width,'height':844})
                for route_name,selector,nav in [('settings/images','#cfToken','preferences'),('ideas','.allIdeas','ideas'),('library','.studioBody form','library')]:
                    await p.goto(base+'/#'+route_name)
                    await p.wait_for_selector(selector)
                    await p.wait_for_timeout(300)
                    assert await p.get_attribute('#'+nav,'aria-current')=='true'
                    values=await p.evaluate("""()=>{
                     const pane=document.querySelector('dialog.page[open],#inboxView:not([hidden])');
                     const delta=pane.getBoundingClientRect().top-document.querySelector('header').getBoundingClientRect().bottom;
                     const buttons=[...document.querySelectorAll('.secretField')].map(row=>Math.abs(row.querySelector('input').getBoundingClientRect().bottom-row.querySelector('button').getBoundingClientRect().bottom));
                     return [delta,...buttons]}""")
                    stats[f'{width}-{nav}']=values
                    assert values[0]>=-1 and all(x<=1 for x in values[1:]), (width,nav,values)
                    await shot(f'10-{width}-{nav}')
                    await p.keyboard.press('Escape')
            assert not errors, errors
            stats['confirmations'] = dialogs
            (out / 'checks.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2))
            print('revision browser OK')
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, Path(sys.argv[1])))
