"""真实 Chrome + 临时服务，按本地帮助契约回放，禁止浏览器外联。"""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from personal_memory_e2e import service


ITEMS = [
    ('network.quick_reads', '公开网页与查询免确认', 'quickReads', '#quickReads'),
    ('memory.extra_history', '云端问答时询问是否补充历史资料', 'askExtraMemory', '#askExtraMemory'),
    ('files.roots', '可信目录与文件搜索', 'localFiles', '#localFiles'),
    ('project.self', '自身项目', 'selfProject', '#selfProject'),
    ('notifications.reminders', '通知节奏', 'rhythm', 'article input[name=start]'),
    ('proactive.followup', '主动建议', 'proactive', 'article > div'),
    ('models.tools', '其他模型 · 按用途分配', 'modelRoles', '#modelRoles'),
    ('goals.resume', '目标', 'goals', 'article input[name=title]'),
]
CATALOG = [dict(id=key, title=name, path=f'设置 → {name}', aliases=[f'别名{i}'], target=target)
           for i, (key, name, target, _) in enumerate(ITEMS)]
CARD = dict(CATALOG[0], summary='当时补入商品名', observed_at=1700000000,
            facts=[dict(label='当时', value='已开')],
            actions=[dict(id=x['target'], label=x['title']) for x in CATALOG] + [
                dict(id='event', label='查看事件', ref='evt-test'),
                dict(id="sourceCheck", label="核对本版本实现"),
                dict(id="editSearch", label="编辑后搜索", ref="测试词"),
                dict(id="job", label="查看提醒", ref=31),
                dict(id="session", label="返回对话", ref=51),
                dict(id="draft", label="打开产物", ref=45),
                dict(id="audit", label="操作记录"),
                dict(id='job', label='错误编号', ref='../9'),
                dict(id='javascript:alert(1)', label='未知操作')])
APPROVAL = dict(tool='search', args=dict(query='测试商品'), reason='补入了商品名',
                reason_code='extra_query', event_id='evt-test', token='test-only')


def check(root):
    with service(root) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        context = browser.new_context()
        base = str(client.base_url).removesuffix('api/')
        requests, errors = [], []
        enabled = True

        def mock(route):
            nonlocal enabled
            req = route.request
            if not req.url.startswith(base):
                return route.abort()
            path = req.url[len(base):]
            body = req.post_data_json if req.method == 'POST' else None
            requests.append((path, body))
            if path == "api/jobs":
                return route.fulfill(json=[dict(id=31, kind="reminder", text="喝水", runs=1, status="完成", sid=51)])
            if path == "api/studio":
                state = route.fetch().json()
                state["drafts"] = [dict(id=45, title="测试草稿", format="md")]
                return route.fulfill(json=state)
            if path == "api/drafts/45":
                return route.fulfill(json=[dict(revision=1, body="候选一", stamp=1700000000)])
            if path == 'api/help/catalog':
                return route.fulfill(json=CATALOG)
            if path == 'api/help/inspect':
                return route.fulfill(json=dict(CARD, summary='重新核实'))
            if path == 'api/decision-events/settings':
                if body:
                    enabled = body['enabled']
                return route.fulfill(json=dict(enabled=enabled))
            if path == 'api/decision' and body.get('token') == 'stale':
                return route.fulfill(status=409, json={'detail': '确认已失效'})
            if path in ('api/help/feedback', 'api/decision'):
                return route.fulfill(json=True)
            if path == 'api/chat':
                events = [('sid', 51), ('text', CARD['summary']), ('help_card', CARD),
                          ('open_read_settings', True), ('product_actions', dict(query='测试商品')),
                          ('state', '空闲')]
                return route.fulfill(body=''.join(json.dumps(dict(kind=k, value=v))+'\n' for k,v in events))
            if path == 'api/history/51':
                return route.fulfill(json=[dict(id=5, content=CARD['summary'], role='assistant', help_card=CARD)])
            return route.continue_()

        context.route('**/*', mock)
        for width in (1280, 390):
            start = len(requests)
            page = context.new_page()
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.set_viewport_size(dict(width=width, height=844))
            page.set_default_timeout(4500)
            page.goto(base)
            page.wait_for_selector('#tryReminder', state='attached')
            page.evaluate('document.querySelector("#preferences").click()')
            search = page.locator('#helpSearch')
            expect(search).to_be_visible(timeout=1500)
            for i, (_, title, target, selector) in enumerate(ITEMS):
                search.fill(f'别名{i}')
                page.locator('#helpResults button').click()
                expect(page.locator(selector).first).to_be_focused()
                expect(page.locator(selector).first).to_be_in_viewport()
                page.click('#close')
                page.evaluate('document.querySelector("#preferences").click()')
            page.click('#close')
            page.fill('#chat textarea', '为什么还弹窗')
            page.click('#send')
            card = page.locator('#log .helpCard').first
            expect(card).to_contain_text('当时补入商品名')
            expect(card).not_to_contain_text('未知操作')
            expect(card).not_to_contain_text('错误编号')
            expect(page.locator('#log').get_by_text('查看联网确认设置', exact=True)).to_have_count(0)
            page.fill('#chat textarea', '未发送草稿')
            first = card.get_by_role('button', name=ITEMS[0][1], exact=True)
            first.click()
            expect(page.locator('#quickReads')).to_be_focused()
            page.click('#close')
            expect(first).to_be_focused()
            expect(page.locator('#chat textarea')).to_have_value('未发送草稿')
            expect(card).to_contain_text('现在 · 重新核实')
            page.fill('#chat textarea', '')
            page.get_by_text('查最新价格 · 编辑后搜索', exact=True).click()
            expect(page.locator('#chat textarea')).to_have_value('/搜索 测试商品')
            page.fill('#chat textarea', '')
            card.locator('summary').first.click()
            for _, name, target, selector in ITEMS[1:]:
                button = card.get_by_role('button', name=name, exact=True)
                button.click()
                expect(page.locator(selector).first).to_be_focused()
                expect(page.locator(selector).first).to_be_in_viewport()
                page.click('#close')
                expect(button).to_be_focused()
            for label, selector in [('查看提醒', '[data-job="31"]'), ('打开产物', '.draftReader'),
                                    ('操作记录', 'dialog > article')]:
                card.get_by_text(label, exact=True).click()
                expect(page.locator(selector)).to_be_focused()
                page.click('#close')
            card.get_by_text('返回对话', exact=True).click()
            expect(page.locator('#chat textarea')).to_be_focused()
            card.get_by_text('编辑后搜索', exact=True).click()
            expect(page.locator('#chat textarea')).to_have_value('/搜索 测试词')
            page.fill('#chat textarea', '')
            page.evaluate('data.projects = {other:"其他项目", self:"自身项目"}; data.self_project = null')
            card.get_by_text('核对本版本实现', exact=True).click()
            expect(card).to_contain_text('尚未配置自身项目')
            expect(page.locator('#chat textarea')).to_have_value('')
            page.evaluate('timelineDesk()')
            expect(page.locator('[name=area]')).to_have_value('')
            page.click('#close')
            page.evaluate('data.self_project="self"')
            card.get_by_text('核对本版本实现', exact=True).click()
            assert page.input_value('#chat textarea').startswith('/项目 ')
            page.fill('#chat textarea', '')
            card.get_by_text('查看事件', exact=True).click()
            expect(card.locator('.helpCard')).to_contain_text('重新核实')
            assert any(path == 'api/help/inspect' and body.get('help_event_id') == 'evt-test'
                       and body['sid'] == 51 for path, body in requests)
            assert not any('projects/' in path for path, _ in requests)
            page.evaluate('openSession(51)')
            expect(card).to_contain_text('当时的状态')
            expect(card).to_contain_text('记录于')
            page.evaluate('(a) => approval(a)', APPROVAL)
            box = page.locator('#approval')
            box.get_by_text('为什么问我').click()
            expect(box.get_by_text('补入了商品名')).to_be_visible()
            settings = box.get_by_text('查看联网确认设置')
            settings.click()
            toggle = page.locator('#quickReads')
            toggle.uncheck()
            expect(toggle.locator('..')).to_contain_text('已保存')
            page.click('#close')
            expect(settings).to_be_focused()
            assert not any(path == 'api/decision' for path, _ in requests[start:])
            with page.expect_response('**/api/decision'):
                box.get_by_text('拒绝并继续离线回答').click()
            expect(box.get_by_text('确认一次')).to_be_disabled()
            assert ('api/decision', dict(accept=False, offline=True, unattended=False, token='test-only')) in requests
            page.evaluate('(a) => approval(a)', dict(APPROVAL, token='other'))
            settings.click()
            page.evaluate('approval(null, {expired:true})')
            expect(page.locator("#warning")).to_contain_text("已过期，尚未执行")
            page.click('#close')
            expect(box).to_be_hidden()
            expect(page.locator("#log").get_by_text('已过期，尚未执行', exact=False)).to_be_focused()
            page.evaluate('(a) => approval(a)', dict(APPROVAL, token='stale'))
            box.get_by_text('拒绝', exact=True).click()
            expect(box).to_be_hidden()
            expect(page.locator('#log')).to_contain_text('确认已失效，请核对操作记录')
            assert ('api/decision', dict(accept=False, unattended=False, token='stale')) in requests
            first.click()
            page.locator('#eventSettings summary').click()
            event_toggle = page.locator('#eventEnabled')
            expect(event_toggle).to_be_checked()
            event_toggle.uncheck()
            expect(page.locator('#eventSettings')).to_contain_text('已保存')
            page.click('#clearEvents')
            page.click('#dangerCancel')
            assert not any(path == "api/decision-events/settings" and body and body["clear"]
                           for path, body in requests[start:])
            page.click('#clearEvents')
            page.click('#dangerAccept')
            expect(page.locator('#eventSettings')).to_contain_text('已清理审批原因')
            assert ('api/decision-events/settings', dict(enabled=False, clear=True)) in requests
            event_toggle.check()
            expect(page.locator('#eventSettings')).to_contain_text('已保存')
            tab = context.new_page()
            tab.goto(base)
            tab.wait_for_selector('#tryReminder', state='attached')
            tab.evaluate('localStorage.setItem("linger.askExtraMemory", "0")')
            expect(page.locator("#askExtraMemory")).not_to_be_checked()
            tab.evaluate('localStorage.setItem("linger.quickReads", "1");localStorage.setItem("linger.askExtraMemory", "1")')
            expect(toggle).to_be_checked()
            expect(page.locator('#askExtraMemory')).to_be_checked()
            tab.close()
            page.evaluate('() => {Storage.prototype.setItem=function(key){if(key.startsWith("linger.quickReads"))throw new Error("quota")}}')
            toggle.click()
            expect(toggle).to_be_checked()
            expect(toggle.locator('..')).to_contain_text('未保存')
            page.click('#close')
            page.evaluate('document.querySelector("#quickReads").remove()')
            first.click()
            expect(page.locator('#warning')).to_contain_text(CARD['path'])
            page.click('#close')
            feedback = [body for path, body in requests[start:] if path == "api/help/feedback"]
            assert {f["outcome"] for f in feedback} == {"opened", "returned", "failed"}
            assert all(set(f) == {"help_id", "outcome"} for f in feedback)
            assert sum(path == "api/chat" for path, _ in requests[start:]) == 1
            assert sum(path == "api/decision" for path, _ in requests[start:]) == 2
            assert not any(path.startswith("api/help/") and "test-only" in str(body) for path,body in requests)
            page.close()
        assert not errors, errors
        browser.close()


if __name__ == '__main__':
    check(Path(os.environ['LINGER_DATA']))
    print('self help browser OK')
