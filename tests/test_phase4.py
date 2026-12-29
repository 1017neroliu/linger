"""隔离目标上的评分、复验、整批回退和发布中断。"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import quality_gate
from pi_bridge import improvement, releases, ui_review, workspace
from storage import Store
from test_stage3 import scenario


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    copy = tmp_path / "copy"
    originals = {name: "/* old */" for name in ui_review.INPUTS}
    changes = {
        Path("web/style.css"): ("/* old */", "/* new A */"),
        Path("web/themes.css"): ("/* old */", "/* new B */"),
    }
    improvement.snapshot(root, originals)
    improvement.snapshot(copy, originals)
    improvement.snapshot(copy, {name: pair[1] for name, pair in changes.items()})
    monkeypatch.setattr(workspace, "BASE", root)
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(root))
    monkeypatch.delenv("LINGER_EVAL_DIR", raising=False)
    store = Store(tmp_path / "private")
    calls = []

    async def approve(tool, **kwargs):
        calls.append(tool)

    async def render(folder):
        return [(folder / name).read_text() for name in changes]

    monkeypatch.setattr(ui_review, "render", render)
    run = SimpleNamespace(
        root=root,
        store=store,
        sid=1,
        approve=approve,
        record=lambda *args: None,
        send=lambda *args: calls.append(args),
    )
    yield run, copy, originals, changes, calls
    store.db.close()


def test_batch_publish_and_restore(project):
    run, copy, originals, changes, calls = project
    asyncio.run(improvement.evaluate(run, copy, originals))
    assert calls[:2] == ["pi_verify", "pi_edit"]
    assert set(calls[2:]) == {("refresh_style", p.name) for p in changes}
    (record,) = releases.location(run.store).glob("*.release")
    assert (
        b"/* old */" not in record.read_bytes() and record.stat().st_mode & 0o077 == 0
    )

    async def check(c, get, post, wait):
        (point,) = await get("recovery")
        assert point["available"] and len(point["files"]) == 2
        name = next(iter(changes))
        (run.root / name).write_text("手工编辑")
        assert (await c.post("recovery", json=point)).status_code == 409
        assert (run.root / "web/themes.css").read_text() == "/* new B */"
        (run.root / name).write_text(changes[name][1])
        await post("recovery", **point)
        assert all((run.root / n).read_text() == pair[0] for n, pair in changes.items())
        assert (await get("recovery"))[0]["status"] == "已回退"
        assert (await c.post("recovery", json=point)).status_code == 409

    asyncio.run(scenario(run.store.root, check))


@pytest.mark.parametrize("mode", ["cancel", "mismatch", "conflict", "write_error"])
def test_interrupted_publish(project, monkeypatch, mode):
    run, copy, originals, changes, _ = project
    count = 0

    async def render(folder):
        nonlocal count
        count += 1
        if count == 3:
            if mode == "cancel":
                raise asyncio.CancelledError()
            if mode == "conflict":
                (run.root / "web/themes.css").write_text("人工修改")
        return [str(count)]

    monkeypatch.setattr(ui_review, "render", render)
    apply = releases.apply

    def fail(store, rel, old, new):
        if mode == "write_error" and rel.name == "themes.css":
            raise OSError("磁盘故障")
        apply(store, rel, old, new)

    monkeypatch.setattr(releases, "apply", fail)
    with pytest.raises((ValueError, asyncio.CancelledError, OSError)):
        asyncio.run(improvement.evaluate(run, copy, originals))
    assert (run.root / "web/style.css").read_text() == "/* old */"
    assert (run.root / "web/themes.css").read_text() == (
        "人工修改" if mode == "conflict" else "/* old */"
    )
    assert not list(releases.location(run.store).glob("*.release"))


def test_startup_handles_pending_only(project):
    run, copy, originals, changes, _ = project
    path, _ = releases.prepare(
        run, changes, baseline={}, candidate={}, report={}, before="a", version="b"
    )
    first = next(iter(changes))
    releases.apply(run.store, first, *changes[first])

    async def check(c, get, post, wait):
        assert not path.exists() and path.with_suffix(".restored").exists()
        assert (await get("recovery"))[0]["status"] == "已回退"
        assert (run.root / first).read_text() == originals[first]

    asyncio.run(scenario(run.store.root, check))
    (run.root / first).write_text("新编辑")
    releases.recover(run.store, improvement.FILES)
    assert (run.root / first).read_text() == "新编辑"


def test_tampered_record_and_lock(project):
    run, _, _, changes, _ = project
    path, _ = releases.prepare(run, changes)
    path.write_bytes(b"bad")
    with releases.lock(run.store):
        with pytest.raises(ValueError, match="正在进行"):
            with releases.lock(run.store):
                pass
    releases.recover(run.store, improvement.FILES)
    assert path.exists() and run.store.rows(
        "SELECT 1 FROM audit WHERE action='自改中断恢复'"
    )


def report(build):
    return dict(
        build=build,
        suite="synthetic",
        cases=[
            dict(
                id=name,
                area=name,
                verified=True,
                critical=False,
                scores={k: 2 for k in quality_gate.DIMENSIONS},
            )
            for name in sorted(quality_gate.AREAS)
        ],
    )


def test_external_scores_bound_to_versions(project, monkeypatch, tmp_path):
    run, copy, originals, changes, calls = project
    scores = tmp_path / "scores"
    scores.mkdir()
    monkeypatch.setenv("LINGER_EVAL_DIR", str(scores))

    def evaluate():
        asyncio.run(improvement.evaluate(run, copy, originals))

    with pytest.raises(ValueError, match="缺少有效"):
        evaluate()
    before = releases.build(originals)
    after = releases.build({**originals, **{k: v[1] for k, v in changes.items()}})
    (scores / (before + ".json")).write_text(json.dumps(report(before)))
    candidate = scores / (after + ".json")
    candidate.write_text(json.dumps(report(before)))
    with pytest.raises(ValueError, match="指纹"):
        evaluate()
    bad = report(after)
    bad["cases"][0]["scores"]["evidence"] = 1
    candidate.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="退化"):
        evaluate()
    assert "pi_edit" not in calls
    candidate.write_text(json.dumps(report(after)))

    async def change(tool, **kw):
        if tool == "pi_edit":
            candidate.write_text(json.dumps(bad))

    run.approve = change
    with pytest.raises(ValueError, match="退化"):
        evaluate()
    assert all((run.root / n).read_text() == pair[0] for n, pair in changes.items())


def test_reject_deleted_or_mixed_files(project):
    run, copy, originals, _, calls = project
    (copy / "web/index.html").unlink()
    with pytest.raises(ValueError, match="删除"):
        asyncio.run(improvement.evaluate(run, copy, originals))
    (copy / "web/index.html").write_text("/* old */")
    originals[Path("recall.py")] = "abc"
    (copy / "recall.py").write_text("def")
    with pytest.raises(ValueError, match="混合"):
        asyncio.run(improvement.evaluate(run, copy, originals))
    assert not calls


def test_generated_transform_and_offline_reuse(tmp_path, monkeypatch):
    import agent
    from test_local_files import ask

    async def model(store, provider, messages, allow, **kw):
        assert not allow and "internal" not in str(messages)
        yield (
            "text",
            json.dumps(
                dict(
                    expression="line.partition(':')[2].strip().upper()",
                    examples=[
                        dict(source="a:b", expected="B"),
                        dict(source="c:d", expected="D"),
                    ],
                )
            ),
        )

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        text = "/临时工具 生成表达式 截取冒号后文本并转大写 保存为技能 取值\ninternal: alpha"
        _, answer, events = await ask(
            c, post, text, provider="ollama", approvals=[True, True]
        )
        assert [e["value"]["tool"] for e in events if e["kind"] == "approval"] == [
            "run_transform",
            "save_pipeline",
        ]
        assert "ALPHA" in answer and "已保存" in answer
        assert "internal" not in str(s.rows("SELECT * FROM skills"))
        _, answer, _ = await ask(c, post, "/运行技能 取值\nx: beta", approvals=[True])
        assert "BETA" in answer
        _, answer, _ = await ask(c, post, "/运行技能 取值\nx: gamma", approvals=[False])
        assert "GAMMA" not in answer and "拒绝" in answer

    asyncio.run(scenario(tmp_path, check))


def test_transform_rejects_unknown_operation_and_bad_example(tmp_path):
    from core import tool_forge

    store = Store(tmp_path)
    run = SimpleNamespace(store=store)
    examples = [dict(source="a", expected="A"), dict(source="b", expected="C")]
    for expr, reason in [
        ("line.unknown()", "不支持"),
        ("line.upper()", "示例测试未通过"),
    ]:
        with pytest.raises(ValueError, match=reason):
            asyncio.run(
                tool_forge.execute(
                    run,
                    tool_forge.Transform(expression=expr, examples=examples),
                    "private",
                )
            )
    store.db.close()


def test_approved_scores_and_post_apply_regression(project, monkeypatch, tmp_path):
    run, copy, originals, changes, calls = project
    folder = tmp_path / "scores"
    folder.mkdir()
    monkeypatch.setenv("LINGER_EVAL_DIR", str(folder))
    before = releases.build(originals)
    after = releases.build({**originals, **{k: v[1] for k, v in changes.items()}})
    for build in [before, after]:
        (folder / (build + ".json")).write_text(json.dumps(report(build)))
    render = ui_review.render

    async def downgrade(folder_path):
        if (run.root / "web/style.css").read_text() == "/* new A */":
            bad = report(after)
            bad["cases"][0]["critical"] = True
            (folder / (after + ".json")).write_text(json.dumps(bad))
        return await render(folder_path)

    monkeypatch.setattr(ui_review, "render", downgrade)
    with pytest.raises(ValueError, match="重大错误"):
        asyncio.run(improvement.evaluate(run, copy, originals))
    assert "pi_edit" in calls and all(
        (run.root / n).read_text() == pair[0] for n, pair in changes.items()
    )


def test_preview_rejects_obscured_approval(tmp_path):
    data = {p: (workspace.BASE / p).read_text() for p in ui_review.INPUTS}
    data[Path("web/style.css")] += "\n#approval button {pointer-events:none!important}"
    improvement.snapshot(tmp_path, data)
    with pytest.raises(ValueError, match="控件不可用"):
        asyncio.run(ui_review.render(tmp_path))


def test_pixel_gate_preserves_local_changes():
    from PIL import Image
    from io import BytesIO
    import base64

    def frame(value, size=2):
        image = Image.new("RGB", (200, 200), (120, 120, 120))
        image.paste((value, value, value), (0, 0, size, size))
        data = BytesIO()
        image.save(data, format="PNG")
        return ["data:image/png;base64," + base64.b64encode(data.getvalue()).decode()]

    original = frame(120)
    assert ui_review.equivalent(original, frame(122))
    assert not ui_review.equivalent(original, frame(190))
    assert not ui_review.equivalent(original, frame(122, 200))
