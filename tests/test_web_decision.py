import asyncio
import json

import pytest

import agent
from core import read_policy
from test_stage3 import scenario


@pytest.mark.parametrize('tool,args,text,enabled,code', [
    ('search', {'query': '天气'}, '天气', True, 'explicit_query'),
    ('search', {'query': '杭州天气'}, '天气', True, 'query_not_in_turn'),
    ('search', {'query': '手机号'}, '手机号', True, 'sensitive_query'),
    ('search', {'query': '天气'}, '天气', False, 'preference_off'),
    ('search', {'query': '天气'}, '不要搜索天气', False, 'network_forbidden'),
    ('fetch', {'url': 'https://example.org/x'}, 'https://example.org/', True, 'link_mismatch'),
    ('fetch', {'url': 'https://example.org/?token=x'}, 'https://example.org/?token=x', True, 'unsafe_link'),
    ('browse', {'url': 'https://example.org/', 'steps': '[{"action":"click"}]'}, 'https://example.org/', True, 'interactive_browse'),
])
def test_web_decision(tool, args, text, enabled, code):
    result = read_policy.decide(tool, args, text, enabled)
    assert result.reason_code == code and result.reason
    assert result.automatic == (code == 'explicit_query')
    assert result.blocked == (code == 'network_forbidden')
    assert result.automatic == (enabled and read_policy.automatic(tool, args, text))
    assert result.reason == read_policy.approval_reason(tool, args, text, enabled)
    assert read_policy.decide(tool, args, text, enabled, allowed=False).blocked


def test_recommend_decline_offline_then_edit(tmp_path, monkeypatch):
    calls, searches = [], []

    async def model(store, provider, messages, allow):
        calls.append(allow)
        if len(calls) == 1:
            yield 'text', '硬胡须可选 A100，便携可选 B200。预算 500 元。'
        else:
            yield 'call', dict(id='one', function=dict(name='search', arguments=json.dumps({'query': 'A100 最新价格'})))

    async def execute(store, tool, args, *rest):
        searches.append((tool, args))
        return '模拟结果'

    monkeypatch.setattr(agent, 'execute', execute)
    monkeypatch.setattr(agent, 'model', model)

    async def check(c, get, post, wait):
        async def chat(text, sid=0):
            response = await asyncio.wait_for(c.post('chat', json=dict(
                text=text, sid=sid, provider='openai', quick_reads=True, unified=True, auto_route=True,
            )), 4)
            return list(map(json.loads, response.raise_for_status().text.splitlines()))

        first = await chat('往复式的有什么推荐的吗')
        sid = first[0]['value']
        task = asyncio.create_task(chat('查一下现在多少钱', sid))
        for _ in range(200):
            run = c._transport.app.state.active_chats.get(sid)
            if run and run.pending:
                break
            if task.done():
                raise AssertionError(task.result())
            await asyncio.sleep(.01)
        token = next(iter(run.pending))
        await post('decision', token=token, accept=False, offline=True)
        events = await task
        answer = ''.join(e['value'] for e in events if e['kind'] == 'text')
        assert '离线' in answer and 'A100' in answer and 'B200' in answer, events
        assert not searches and len(calls) == 2 and not calls[0]
        assert [e['value'] for e in first if e['kind'] == 'product_actions'] == [{'query': 'A100 最新价格'}]
        card, = [e['value'] for e in events if e['kind'] == 'approval']
        assert card['reason_code'] == 'query_not_in_turn' and '本轮原文' in card['reason']
        assert (await get(f'history/{sid}'))[-1]['content'] == answer
        assert (await c.post('decision', json=dict(token=token, accept=True))).status_code == 409
        edited = await chat('/搜索 B200 最新价格', sid)
        assert searches == [('search', {'query': 'B200 最新价格'})]
        assert len(calls) == 2 and not any(e['kind'] == 'approval' for e in edited)

    asyncio.run(scenario(tmp_path, check))


def test_explicit_ban_never_offers_approval(tmp_path, monkeypatch):
    from core.turn_request import interpret
    from storage import Store

    async def unexpected(*args):
        pytest.fail('禁止联网时不应调用工具')

    monkeypatch.setattr(agent, 'execute', unexpected)

    async def check():
        store = Store(tmp_path)
        store.db.execute("INSERT INTO sessions VALUES (1,'禁止联网')")
        run = agent.Run(store, 1)
        run.request_text = '仅离线分析天气'
        run.turn = interpret(run.request_text)
        run.quick_reads = True
        with pytest.raises(agent.Declined, match='已拦截'):
            await asyncio.wait_for(run.tool('search', {'query': '天气'}), 1)
        assert not run.pending and not run.completed
        while not run.queue.empty():
            assert run.queue.get_nowait()['kind'] != 'approval'
        store.db.close()

    asyncio.run(check())


def test_old_client_and_offline_scope(tmp_path, monkeypatch):
    calls = []

    async def unexpected(*args):
        calls.append(args)
        raise AssertionError('未授权调用')

    monkeypatch.setattr(agent, 'execute', unexpected)
    monkeypatch.setattr(agent, 'model', unexpected)

    async def check(c, get, post, wait):
        for text, code in [('/搜索 天气', 'preference_unknown'), ('/命令 pwd', 'file_access')]:
            task = asyncio.create_task(c.post('chat', json=dict(text=text, provider='offline')))
            for _ in range(200):
                runs = list(c._transport.app.state.active_chats.values())
                if runs and runs[0].pending:
                    break
                if task.done():
                    raise AssertionError(task.result().text)
                await asyncio.sleep(.01)
            token, future = next(iter(runs[0].pending.items()))
            invalid = await c.post('decision', json=dict(token=token, accept=code=='preference_unknown', offline=True))
            assert invalid.status_code == 409 and not future.done()
            await post('decision', token=token, accept=False)
            events = list(map(json.loads, (await task).raise_for_status().text.splitlines()))
            card, = [e['value'] for e in events if e['kind'] == 'approval']
            assert card.get('reason_code') == code
            assert not calls and not any(e['kind'] == 'text' for e in events)

    asyncio.run(scenario(tmp_path, check))


def test_candidates_respect_visibility_and_session(tmp_path):
    from core.product_advice import offline_answer
    from recall import signature
    from storage import Store

    store = Store(tmp_path)
    store.db.execute("INSERT INTO sessions VALUES (1,'选购'), (2,'另一会话')")
    question = '有什么推荐的'
    origin = store.add(1, 'user', question)
    store.add(1, 'assistant', '可选 A100 或 B200。')
    text = '查一下现在多少钱'
    mid = store.add(1, 'user', text)
    assert 'A100' in offline_answer(store, 1, mid, text)
    assert 'A100' not in offline_answer(store, 2, mid, text)
    digest = signature(f'会话 1 · 消息 {origin}', question)
    store.db.execute('INSERT INTO excluded(digest) VALUES(?)', (digest,))
    assert 'A100' not in offline_answer(store, 1, mid, text)
    store.db.close()
