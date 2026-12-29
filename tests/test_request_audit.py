"""用独立数据目录检查跨接口诊断、请求隔离和脱敏。"""

import asyncio

import httpx

from app import create_app


def test_request_audit(tmp_path, monkeypatch, caplog):
    app = create_app(tmp_path)
    store = app.state.discovery.store

    def fail(*args):
        raise RuntimeError('private-sample /home/hidden')

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url='http://localhost/api/', headers={'X-Linger': '1'},
        ) as client:
            invalid, unknown = await asyncio.gather(
                client.get('history/private-sample?name=private-sample'),
                client.get('missing/private-sample'),
            )
            assert invalid.status_code == 422 and '输入格式' in invalid.json()['detail']
            assert unknown.status_code == 404
            trace = invalid.headers['X-Linger-Request']
            other = unknown.headers['X-Linger-Request']
            assert trace != other
            store.audit(None, f'请求 {trace} · 路由', 'private-sample /home/hidden')
            store.audit(None, f'请求 {trace} · private-sample', '失败 · private-sample')
            for _ in range(105):
                store.audit(None, '无关', '无关')
            events = await client.get('audit/' + trace)
            assert len(events.json()) == 3
            assert '/api/history/{sid} · HTTP 422' in events.text
            assert 'private-sample' not in events.text and '无关' not in events.text
            assert '未知接口 · HTTP 404' in (await client.get('audit/' + other)).text
            assert (await client.get('audit/000000000000')).json() == []
            assert (await client.get('audit/abc*')).status_code == 400
            denied = await client.get('audit/' + trace, headers={'X-Linger': '0'})
            assert denied.status_code == 403 and 'X-Linger-Request' not in denied.headers
            monkeypatch.setattr(store, 'settings', fail)
            error = await client.get('home?name=private-sample')
            assert error.status_code == 500 and '核对操作结果' in error.json()['detail']
            detail = await client.get('audit/' + error.headers['X-Linger-Request'])
            assert '/api/home · HTTP 500' in detail.text
            assert 'private-sample' not in error.text + detail.text + caplog.text
            monkeypatch.setattr(store, 'audit', fail)
            assert (await client.get('history/bad')).status_code == 422

    try:
        asyncio.run(check())
    finally:
        store.db.close()
