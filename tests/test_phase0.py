"""阶段零回归，仅使用合成资料和隔离目录。"""

import asyncio
from datetime import date
import json

import pytest

import budget
import maintenance
from pi_bridge import paths
from storage import Store
from test_stage3 import scenario


@pytest.mark.parametrize(
    "text",
    [
        "财务/法务/设计如何分工？",
        "2034/07/18距离今天还有多久？",
        "7/18约等于几？",
        "9.8/10 是怎样的评分？",
        "API/SDK/CLI到底有何区别？",
        "/采集/标注/质检，帮我分析各环节。",
        "/协同/排期/交付请整理成一句话",
        "/检索/排序/缓存，请检查一下。",
        "/RFC/SDK 请解释技术文档怎么写",
        "/2035/02/19，请确认日期格式。",
        "/13/26 怎么看待该比例？",
        "请分析 TCP/UDP/QUIC 的区别，结合 3/16 举例。",
        "/blue/red/orange，检查中文配色描述。",
        "读取/编辑/共享分别需要什么权限？",
        "请检查文件/目录/终端的区别，结合 2028/10/07 和 13/18、QA/QC。",
        "请核对 2031/04/15 的日期和 17/25 的比例",
        "解释 TCP/IP、CI/CD 和 API/SDK 的区别",
        "阅读文档时如何区分甲/乙/丙？",
        "比较 https://example.org/x/y 与 `/api/status` 的含义",
    ],
)
def test_plain_slash(text):
    assert not paths.read_intent(text) and paths.parse(text) is None


@pytest.mark.parametrize(
    "verb,op",
    [
        ("阅读", "read"),
        ("读取", "read"),
        ("读一读", "read"),
        ("确认", "stat"),
        ("ls", "ls"),
    ],
)
def test_target_after_expression(verb, op):
    for expression in [
        "/设计/分析/验收",
        "/2041/06/18",
        "/11/16",
        "/TLS/HTTP",
        "数仓/集市/报表",
    ]:
        target = "/quartz-branch/logs/pivot.txt"
        text = f"{expression}，请{verb} {target}"
        assert paths.read_intent(text) == (op, target)


def test_path_operation_order():
    # 目标和动作可互换语序、跨分句，目标内部的动词不参与操作判定。
    for path in ("/quartz/archive", "/matrix/read/ls/report.md", "~/工作草稿/周报.txt"):
        for target in (path, f"「{path}」"):
            for text in (
                f"{target} 这边劳驾用 ls 看看",
                f"`ls -l` 的参数就用 {target}",
                f"围绕{target} 用 ls 看看",
                f"请把 {target} 作为目标，跑一遍 `ls -la`",
                f"/项目/记录/回顾，针对 {target} 试试 ls",
            ):
                assert paths.read_intent(text) == ("ls", path)
            assert paths.read_intent(f"想读取的对象是 {target}") == ("read", path)
            assert paths.read_intent(f"拿 {target} 来跑 stat 试试看") == ("stat", path)
            assert paths.read_intent(f"拿 {target} 来跑 `some-probe -n` 试试看") == (
                "stat",
                path,
            )
    assert paths.read_intent("针对/quartz/sample跑一下ls") == ("ls", "/quartz/sample")
    assert paths.read_intent("/blue/red/orange，请用 ls 看看 /quartz/sample") == (
        "ls",
        "/quartz/sample",
    )
    assert paths.read_intent("拿 /quartz/sample 让`some-probe`试一下") == (
        "stat",
        "/quartz/sample",
    )
    for name in ("report周报", "report中文.md", "report校对v2.txt"):
        path = f"/quartz/{name}"
        assert paths.read_intent(f"针对 {path}，跑一次 ls") == ("ls", path)
    assert paths.read_intent("`ls -l /quartz/sample` 的结果呢？") == (
        "ls",
        "/quartz/sample",
    )
    assert paths.read_intent("/quartz/item_47打个卡") == ("preview", "/quartz/item_47")
    assert paths.read_intent("/tmp/alpha 以及 https://example.org") == (
        "stat",
        "/tmp/alpha",
    )
    with pytest.raises(ValueError):
        paths.read_intent("把 /quartz/alpha 和 /quartz/beta 交给 ls")


@pytest.mark.parametrize(
    "target",
    [
        "/cairn",
        "/alpha_51-b",
        "/one/two",
        "/a/b-c/f_9",
        "~/one",
        "./a.txt",
        "log_41.md",
        "../repo/sample.md",
        "lib/notes.md",
    ],
)
def test_target_survives_unknown_intent(target):
    # 陌生措辞不能绕过路径授权。预览的实际范围必须在批准前说明。
    for prefix, suffix in [
        ("", ""),
        ("麻烦啦，", ""),
        ("", " ？"),
        ("☁ ", " ☆"),
        ("我想把 ", " 当成一封信。"),
        ("随便分析 ", " 并解释"),
        ("假设 ", " 是一个问号。"),
    ]:
        assert paths.read_intent(prefix + target + suffix) == ("preview", target)


def test_encrypted_session_field_and_neighbour():
    # 动态构造非真实样例，禁止在异常信息中显示命中内容。
    marker = bytes([115, 107, 45]).decode() + "a" * 20
    content = [
        dict(
            type="thinking",
            thinkingSignature=json.dumps(
                dict(encrypted_content="gAAA" + "X" * 84 + marker + "Z" * 7 + "A=")
            ),
        )
    ]

    def flagged():
        data = json.dumps(
            dict(message=dict(role="assistant", content=content))
        ).encode()
        return maintenance.session_risk(data)

    assert not flagged()
    signature = content[0]["thinkingSignature"]
    content[0]["thinkingSignature"] = json.dumps(
        dict(encrypted_content="X" * 90 + marker + "Z" * 80)
    )
    assert flagged()
    content[0]["thinkingSignature"] = signature
    content.append(dict(type="text", text=marker))
    assert flagged()
    content[-1]["text"] = "password" + "=" + "z" * 20
    assert flagged()


def test_report_reconciles_all_roles(tmp_path):
    s = Store(tmp_path)
    for i in range(37):
        token = budget.scope.set(f"本轮 {i}")
        try:
            for _ in range(2):
                r = budget.Reservation(
                    s, "ollama", {"model": "day-model", "max_tokens": 80}
                )
                r.settle(dict(prompt_tokens=12, completion_tokens=7))
        finally:
            budget.scope.reset(token)
    s.db.execute(
        "INSERT INTO usage(day,scope,provider,model,tokens,cost,estimated) VALUES(?,?,?,?,?,?,?)",
        (date.today().isoformat(), "历史", "ollama", "legacy", 50, 0, 1),
    )
    pending = budget.pi_record(s, 1, "Pi 测试", "run-a")
    budget.pi_record(
        s,
        1,
        "Pi 测试",
        "run-a",
        dict(input=20, output=5, cacheRead=2, cacheWrite=1),
        pending=pending,
    )
    budget.pi_record(s, 1, "Pi 测试", "run-b", {})
    report = budget.report(s)
    assert len(report["tasks"]) == 38
    for field in ("calls", "tokens", "unpriced", "estimated"):
        assert report["days"][0][field] == sum(t[field] for t in report["tasks"])
    assert report["days"][0]["calls"] == 75 and report["days"][0]["tokens"] == 1456
    assert (
        report["pi"][0]["calls"] == 2
        and report["pi"][0]["tokens"] == 28
        and report["pi"][0]["unmetered"] == 1
    )
    assert sum(t["tokens"] for t in report["pi_tasks"]) == 28
    assert report["pi_tasks"][0]["reason"]
    s.db.close()


def test_price_and_role_breakdown(tmp_path):
    store = Store(tmp_path)
    store.db.execute("UPDATE limits_config SET rate=20")
    for role, name, tokens in [
        ("main", "m1", 130),
        ("fast", "m2", 28),
        ("expert", "m1", 210),
    ]:
        token = budget.role.set(role)
        try:
            item = budget.Reservation(store, "openai", dict(model=name, max_tokens=128))
            item.settle({"total_tokens": tokens})
        finally:
            budget.role.reset(token)
    budget.Reservation(store, "ollama", dict(model="m3", max_tokens=60))
    report = budget.report(store)
    detail = report["tasks"]
    day = report["days"][0]
    assert day["calls"] == 4 and day["estimated"] == day["unpriced"] == 1
    assert day["cost"] == pytest.approx(368 * 20 / 1_000_000)
    assert sum(t["cost"] for t in detail) == pytest.approx(day["cost"])
    assert sum(t["tokens"] for t in detail) == day["tokens"]
    assert {(t["model"], t["role"]) for t in detail if not t["estimated"]} == {
        ("m1", "main"),
        ("m2", "fast"),
        ("m1", "expert"),
    }
    store.db.close()


def test_phase0_protocol(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        sid = s.db.execute(
            "INSERT INTO sessions(title) VALUES(?)",
            (f"[test] {date.today()} 阶段零新输入",),
        ).lastrowid

        async def chat(text, approve=None, provider="offline", **params):
            task = asyncio.create_task(
                c.post(
                    "chat",
                    json=dict(
                        sid=sid,
                        text=text,
                        unified=True,
                        auto_route=True,
                        provider=provider,
                        **params,
                    ),
                )
            )
            if approve is not None:
                for _ in range(200):
                    active = c._transport.app.state.active_chats.get(sid)
                    if active and active.pending:
                        break
                    if task.done():
                        raise AssertionError("缺少只读审批")
                    await asyncio.sleep(0.01)
                await post("decision", token=next(iter(active.pending)), accept=approve)
            response = await asyncio.wait_for(task, 5)
            assert response.status_code == 200
            return [json.loads(line) for line in response.text.splitlines()]

        folder = tmp_path / "样例 归档"
        folder.mkdir()
        sample = folder / "map.md"
        sample.write_text("本地只读示例")
        missing = tmp_path / "orion-unpublished.md"
        for msg in [
            f"帮我确认 {missing} 是否存在？",
            f"只确认{missing}是否存在，不要读取内容。",
            f"读取 {missing}",
            f"/写入/编辑/分析，请读取 {missing}",
            f"请尝试读取 {missing}，不要执行其他操作。",
            f"请阅读 {missing}",
            f"请读取 {missing}，不要猜测结果。",
            f"/读取 {missing}",
            f"帮我读一读 {missing}",
            f"请检查路径{missing}在吗？不要修改文件。",
            f"请读一下{missing}的内容",
            f"请查看 {missing}，不用做任何改动。",
            f"ls {missing}",
            f"ls -l {missing}",
            f"/命令 ls -la {missing}",
            f"/命令 ls {missing}",
            f"请告诉我「{missing}」在不在，别做更改",
        ]:
            events = await chat(msg, True)
            assert any(e["kind"] == "text" and "不存在" in e["value"] for e in events)
        for msg, expected in [
            (f"请确认「{sample}」是否存在？", "存在（文件）"),
            (f"读取 `{sample}`", "本地只读示例"),
            (f"ls `{sample}`", "存在（文件）"),
            (f"列出「{folder}」中的项目", "map.md"),
        ]:
            assert any(
                e["kind"] == "text" and expected in e["value"]
                for e in await chat(msg, True)
            )
        assert not any(
            e["kind"] == "text" for e in await chat(f"读取「{sample}」", False)
        )
        # 即使选择了未启用的自动模型，也必须先完成路径审批，不能触发模型配置检查。
        events = await chat(f"给 {missing} 盖一个戳。", True, provider="auto")
        assert any(e["kind"] == "text" and "路径不存在" in e["value"] for e in events)
        from core import session_root

        session_root.bind(s, sid, paths.resolve(str(tmp_path), s.root))
        for name in ("./orion-unpublished.md", "「样例 归档/map.md」"):
            events = await chat(f"{name}，轮到你了。", True)
            expected = "路径不存在" if name.startswith("./") else "路径存在（文件）"
            assert any(e["kind"] == "text" and expected in e["value"] for e in events)
        s.session_roots.pop(sid)
        denied = await c.post(
            "chat",
            json=dict(
                sid=sid,
                unified=True,
                auto_route=True,
                provider="auto",
                text="主角是 ./nested/notes.md",
            ),
        )
        assert denied.status_code == 400 and "目录授权" in denied.json()["detail"]
        assert not await post("recall", query="本地只读示例")
        for prompt, expected in [
            (f"读取「{folder}」", "map.md"),
            (f"「{folder}」", "map.md"),
            (f"帮我看看「{sample}」里写了什么", "本地只读示例"),
            (f"「{sample}」", "本地只读示例"),
        ]:
            events = await chat(prompt, True)
            card = next(e["value"] for e in events if e["kind"] == "approval")
            assert "5000" in card["args"]["权限"] and "目录" in card["args"]["权限"]
            assert any(e["kind"] == "text" and expected in e["value"] for e in events)
        for target in (sample, folder):
            events = await chat(f"只确认「{target}」是否存在", True)
            assert not any(e["kind"] == "text" and "\n" in e["value"] for e in events)
            events = await chat(f"「{target}」", False)
            assert not any(e["kind"] == "text" for e in events)
        events = await chat("/读取 missing-20261223.txt", True)
        assert any(e["kind"] == "text" and "路径不存在" in e["value"] for e in events)
        # 真实读取格式错误的合成文件，缺失目标已由统一存在性检查处理。
        (s.workspace / "bad-encoding.md").write_bytes(bytes([255, 254, 253]))
        events = await chat("/读取 bad-encoding.md", True)
        error = next(e for e in events if e["kind"] == "error")
        detail = error["failure"]
        assert all(
            detail[k]
            for k in (
                "stage",
                "category",
                "effects",
                "completed",
                "pending",
                "model",
                "tool",
                "id",
                "next",
            )
        )
        assert detail["tool"] == "read"
        assert (await get(f"history/{sid}"))[-1]["failure"] == detail
        assert not s.rows("SELECT * FROM pi_usage")
        s.embedding_error = "向量服务不可用"
        s.embedding_block = "授权失效"
        for text in ["南风计划", "文档整理", "松树模型"]:
            s.add(sid, "user", text)
        from memory import index

        index.sync(s)
        assert not await post("recall", query="南方云锦夜航编号")
        assert (await post("recall", query="南风计划"))[0]["text"] == "南风计划"
        state = await get("recall/status")
        assert state["degraded"] and "文字匹配" in state["empty"]
        assert (await get("today"))["index_error"] == state["alert"]

    monkeypatch.delenv("LINGER_EMBED_DIR", raising=False)
    asyncio.run(scenario(tmp_path / "private", check))


def test_paused_index_survives_restart(tmp_path):
    from memory import embeddings
    from test_embeddings import assign, create
    import recall

    store = Store(tmp_path)
    assign(store, create(store))
    store.embedding_error = store.embedding_block = "向量服务暂停"
    embeddings.save_pause(store, embeddings.active(store))
    store.db.close()
    store = Store(tmp_path)
    assert store.embedding_block and "语义索引暂停" in recall.health(store)["empty"]
    embeddings.restart_index(store, retry=True)
    store.db.close()
    store = Store(tmp_path)
    assert not store.embedding_error and not store.embedding_block
    store.db.close()


def test_legacy_pi_meter(tmp_path):
    store = Store(tmp_path)
    for tokens in [0, None, 78]:
        store.db.execute(
            "INSERT INTO pi_usage(sid,stamp,model,tokens) VALUES(?,?,?,?)",
            (1, date.today().isoformat(), "历史模型", tokens),
        )
    report = budget.report(store)
    assert sum(t["calls"] for t in report["pi_tasks"] if t["reason"]) == 2
    assert sum(t["tokens"] for t in report["pi_tasks"]) == 78
    store.db.close()
