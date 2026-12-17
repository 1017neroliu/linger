import asyncio
import time
from datetime import datetime

import httpx
import pytest

import agent
import budget
import jobs
import studio
from app import create_app
from storage import Store, atomic


async def scenario(root, fn):
    app = create_app(root)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost/api/",
            headers={"X-Linger": "1"},
        ) as client:

            async def post(path, **kw):
                return (await client.post(path, json=kw)).raise_for_status().json()

            async def get(path):
                return (await client.get(path)).raise_for_status().json()

            async def wait(ident, runs=1):
                for _ in range(100):
                    j = next(j for j in await get("jobs") if j["id"] == ident)
                    if j["runs"] >= runs:
                        return j
                    await asyncio.sleep(0.03)
                raise AssertionError("任务超时")

            await fn(client, get, post, wait)


def test_monitor_change_and_silence(tmp_path, monkeypatch):
    values = iter(["100", "100", "98"])

    def page(url, raw):
        return '<p>noise</p><span class="price">' + next(values) + "</span>"

    monkeypatch.setattr(studio, "webpage", page)

    async def check(c, get, post, wait):
        w = await post(
            "watches",
            title="票价",
            url="https://example.com",
            selector=".price",
            start=0,
            end=0,
        )
        i = w["id"]
        await wait(i)
        await post(f"watches/{i}/run")
        await wait(i, 2)
        assert not await get("deliveries?after=0")
        await post(f"watches/{i}/run")
        await wait(i, 3)
        rows = await get("deliveries?after=0")
        assert (
            len(rows) == 1
            and "100" in rows[0]["content"]
            and "98" in rows[0]["content"]
            and rows[0]["sid"] == w["sid"]
        )
        hour = datetime.now().hour
        quiet = await post("watches", title="安静", start=hour, end=(hour + 2) % 24)
        await wait(quiet["id"])
        assert (await get("studio"))["watches"][0]["baseline"] is None
        await post(f"jobs/{i}/cancel")

    asyncio.run(scenario(tmp_path, check))


def test_goal_ideas_and_versions(tmp_path, monkeypatch):
    async def fake(store, provider, messages, allow):
        assert not allow
        yield "text", "第二版" if "精简" in messages[0]["content"] else "第一步交付"

    monkeypatch.setattr(jobs, "model", fake)

    async def check(c, get, post, wait):
        plan = await post(
            "plans", goal=True, title="分享", prompt="拟定开场", provider="ollama"
        )
        state = await get("studio")
        assert state["goals"][0]["sid"] == plan["sid"]
        j = await wait(state["progress"][0]["job"])
        assert j["status"] == "完成"
        path = f"drafts/{plan['draft']}"
        edit = await post(path, revision=1, feedback="精简", provider="ollama")
        await wait(edit["id"])
        assert [v["body"] for v in await get(path)] == ["第二版", "第一步交付"]
        assert (await c.get(path + "/export/2")).text == "第二版"
        assert "第二版" in (await get("deliveries?after=0"))[-1]["content"]
        assert all(
            m["role"] != "delivery" for m in await get("history/" + str(plan["sid"]))
        )
        assert (
            await c.post(path, json={"revision": 1, "body": "覆盖"})
        ).status_code == 400
        await post("note", name="USER.md", content="想学习摄影\n想去徒步", original="")
        first, second = (await get("studio"))["ideas"]
        await post("ideas", key=first["key"], reject=True)
        rejected = Store(tmp_path).rows("SELECT until FROM ideas")[0]["until"]
        assert rejected > time.time() + 604790
        j = await post("ideas", key=second["key"], provider="ollama")
        assert (await wait(j["id"]))["status"] == "完成"
        assert not (await get("studio"))["ideas"]
        assert (
            await c.post("ideas", json=dict(key=second["key"], provider="ollama"))
        ).status_code == 400

    asyncio.run(scenario(tmp_path, check))


def test_safe_checklist_and_relation(tmp_path, monkeypatch):
    prompts = []

    async def fake(store, provider, messages, allow):
        prompts.append(messages[0]["content"])
        yield "text", "ok"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        d = await post(
            "plans", title="清单", format="check", prompt="<script>test</script>"
        )
        result = (await c.get(f"drafts/{d['draft']}/export/1")).text
        assert "<script>" not in result and "checkbox" in result
        await post("relations", person="阿林", link="加入", other="合唱团")
        for text in ["天气", "阿林"]:
            await c.post("chat", json=dict(provider="ollama", text=text))
        assert "合唱团" not in prompts[0] and "合唱团" in prompts[1]
        await post("relations/1/remove")
        assert not (await get("studio"))["relations"]

    asyncio.run(scenario(tmp_path, check))


def test_curation_restore_conflict_and_cron(tmp_path):
    async def check(c, get, post, wait):
        name = next(n for n in await get("notes") if n[0].isdigit())
        await post(
            "note",
            name=name,
            original="",
            content="决定：周四出发\n决定：周四出发\n临时草稿",
        )
        await post("reviews", cron="0 23 * * *")
        store = Store(tmp_path)
        store.db.execute("UPDATE jobs SET due=0 WHERE kind='curate'")
        await wait(1)
        text = store.notes()["MEMORY.md"]
        assert text.count("周四出发") == 1 and name in text and "临时草稿" not in text
        atomic(store.memory / "MEMORY.md", text + "人工修改")
        assert (await c.post("reviews/1/undo", json={})).status_code == 400
        atomic(store.memory / "MEMORY.md", text)
        await post("reviews/1/undo")
        assert store.notes()["MEMORY.md"] == ""
        assert await post("reviews") == "没有新增条目"

    asyncio.run(scenario(tmp_path, check))


def test_low_budget_no_request(tmp_path, monkeypatch):
    calls = []

    def reject(*a, **kw):
        calls.append(1)
        raise AssertionError("请求不应发出")

    monkeypatch.setattr(httpx.AsyncClient, "stream", reject)

    async def check(c, get, post, wait):
        await post("budget", daily=1)
        assert (
            "预算不足"
            in (await c.post("chat", json={"text": "hi", "provider": "ollama"})).text
        )
        j = await post("jobs", kind="agent", text="hi", provider="ollama")
        result = await wait(j["id"])
        assert (
            "预算不足" in result["result"] and result["status"] == "失败" and not calls
        )

    asyncio.run(scenario(tmp_path, check))


def test_reservations(tmp_path):
    store = Store(tmp_path)
    body = {"model": "x", "max_tokens": 2048}
    store.db.execute("UPDATE limits_config SET rate=100,money=0.3")
    first = budget.Reservation(store, "openai", body)
    with pytest.raises(ValueError):
        budget.Reservation(store, "openai", body)
    first.settle({"total_tokens": 500})
    assert budget.report(store)["days"][0]["cost"] == pytest.approx(0.05)
    store.db.execute("UPDATE limits_config SET task=3000,money=0")
    token = budget.scope.set("one")
    try:
        budget.Reservation(store, "ollama", body)
        with pytest.raises(ValueError):
            budget.Reservation(store, "ollama", body)
    finally:
        budget.scope.reset(token)


def test_local_calendar_and_task_cost(tmp_path):
    async def check(c, get, post, wait):
        w = await post("watches", title="日程", calendar=True, start=0, end=0)
        await wait(w["id"])
        await post("jobs", kind="reminder", text="会议", due=time.time() + 3600)
        await post(f"watches/{w['id']}/run")
        await wait(w["id"], 2)
        assert "会议" in (await get("deliveries?after=0"))[0]["content"]
        await post("budget", rate=100, per_task=0.01)
        with pytest.raises(ValueError, match="预算不足"):
            budget.Reservation(
                Store(tmp_path), "openai", {"model": "x", "max_tokens": 2048}
            )

    asyncio.run(scenario(tmp_path, check))


def test_artifact_approval_and_expiry(tmp_path, monkeypatch):
    import json
    from recall import search

    store = Store(tmp_path)
    jobs.Jobs(store)
    store.db.execute("INSERT INTO sessions VALUES(1,'test')")
    atomic(store.memory / "MEMORY.md", "待办：早餐【截至 2000-01-01】")
    studio.curate(store)
    assert store.notes()["MEMORY.md"].startswith("[已过期]") and not search(
        store, "早餐"
    )

    async def fake(store, provider, messages, allow):
        assert "早餐" not in messages[0]["content"]
        if allow:
            yield (
                "call",
                dict(
                    id="artifact",
                    function=dict(
                        name="artifact",
                        arguments=json.dumps(
                            dict(title="标题", body="正文", format="md")
                        ),
                    ),
                ),
            )
        else:
            yield "text", "已创建"

    monkeypatch.setattr(agent, "model", fake)

    async def check():
        for accept in [False, True]:
            run = agent.Run(store, 1)
            task = asyncio.create_task(run.start("ollama", "生成文档"))
            while True:
                event = await asyncio.wait_for(run.queue.get(), 2)
                if event is None:
                    break
                if event["kind"] == "approval":
                    run.pending[event["value"]["token"]].set_result(accept)
            await task
            assert len(store.rows("SELECT * FROM versions")) == int(accept)

    asyncio.run(check())


def test_background_timeout_partial_retry(tmp_path, monkeypatch):
    assert jobs.AGENT_TIMEOUT == 900

    async def slow(*args):
        yield "text", "未完成正文"
        await asyncio.sleep(30)

    async def success(*args):
        yield "text", "完整正文"

    async def check(c, get, post, wait):
        monkeypatch.setattr(jobs, "AGENT_TIMEOUT", 0.15)
        monkeypatch.setattr(jobs, "model", slow)
        d = await post(
            "plans", title="长任务", goal=True, provider="ollama", prompt="撰写"
        )
        ident = (await get("studio"))["progress"][0]["job"]
        row = await wait(ident)
        assert (
            row["status"] == "失败"
            and "执行时限" in row["result"]
            and "未完成正文" in row["result"]
        )
        assert not await get(f"drafts/{d['draft']}")
        monkeypatch.setattr(jobs, "model", success)
        await post(f"jobs/{ident}/retry", runs=1)
        assert (
            await c.post(f"jobs/{ident}/retry", json=dict(runs=1))
        ).status_code == 409
        result = await wait(ident, 2)
        assert result["status"] == "完成" and result["sid"] == d["sid"]
        assert (await get(f"drafts/{d['draft']}"))[0]["body"] == "完整正文"

    asyncio.run(scenario(tmp_path, check))


def test_long_markdown_revision(tmp_path, monkeypatch):
    original = "### 报告\n\n" + ("**正文**\n\n" * 3000) + "最后一行"

    async def fake(store, provider, messages, allow):
        assert (
            original in messages[0]["content"]
            and "请保留表格" in messages[0]["content"]
        )
        yield "text", "### 新报告"

    monkeypatch.setattr(jobs, "model", fake)

    async def check(c, get, post, wait):
        draft = await post("plans", title="长文", prompt=original)
        path = f"drafts/{draft['draft']}"
        j = await post(path, revision=1, provider="ollama", feedback="请保留表格")
        assert (await wait(j["id"]))["status"] == "完成"
        assert [v["body"] for v in await get(path)] == ["### 新报告", original]
        assert (await c.get(path + "/export/1")).text == original
        assert (
            await c.post(
                "jobs", json=dict(kind="agent", provider="ollama", text=original)
            )
        ).status_code == 422

    asyncio.run(scenario(tmp_path, check))


def test_resources_switch_and_crossings(tmp_path, monkeypatch):
    import host_metrics

    values = iter([40, 55, 93, 96, 50])

    async def sample():
        return {
            "cpu": [next(values), "全核"],
            "memory": [60, "可用"],
            "disk": [70, "根分区"],
        }

    monkeypatch.setattr(host_metrics, "sample", sample)

    async def check(c, get, post, wait):
        w = await post("watches", title="CPU", start=0, end=0, cron="0 9 * * *")
        i = w["id"]
        await wait(i)
        await post(f"watches/{i}/resources", cpu=90, memory=80, disk=85)
        await wait(i, 2)
        for n in range(3, 7):
            await post(f"watches/{i}/run")
            await wait(i, n)
        row = (await get("studio"))["watches"][0]
        assert (
            row["selector"] == "@host"
            and row["cron"] == "0 9 * * *"
            and row["sid"] == w["sid"]
            and row["sampled"]
        )
        alerts = await get("deliveries?after=0")
        assert len(alerts) == 2
        assert "达到阈值" in alerts[0]["content"] and "恢复正常" in alerts[1]["content"]
        assert (
            await c.post("watches", json={"title": "bad", "resources": {"cpu": 101}})
        ).status_code == 422
        assert (
            await c.post(
                "watches",
                json={"title": "bad", "resources": {}, "url": "https://example.org/"},
            )
        ).status_code == 400

    asyncio.run(scenario(tmp_path, check))


def test_profile_manual_review(tmp_path):
    async def check(c, get, post, wait):
        line = "长期：学习人工智能 Agent 技术"
        profile = line + "\n未标记内容"
        await post("note", name="USER.md", content=profile, original="")
        store = Store(tmp_path)
        assert studio.curate(store) == "没有新增条目"
        report = await post("reviews", detailed=True)
        assert (
            report["added"] == [f"- {line} 〔来源 USER.md〕"] and report["matched"] == 1
        )
        assert (await post("reviews", detailed=True))["duplicate"] == 1
        assert len((await get("studio"))["reviews"]) == 1
        await post("reviews/1/undo")
        assert (await post("reviews", detailed=True))["retired"] == 1
        assert store.notes()["USER.md"] == profile and not store.notes()["MEMORY.md"]

    asyncio.run(scenario(tmp_path, check))
