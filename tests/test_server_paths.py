import asyncio
from pathlib import Path
import pytest
from pi_bridge import paths, workspace, PiRun
from storage import Store
from test_stage3 import scenario


@pytest.mark.parametrize(
    "text,expected",
    [
        ("请分析 `/srv/demo project/app.py` 的逻辑", "/srv/demo project/app.py"),
        ("帮我看一下/home/user/demo，分析结构", "/home/user/demo"),
        ("读取 ~/Documents/周报.md 并总结", "~/Documents/周报.md"),
        ("/项目 /srv/demo 分析", "/srv/demo"),
        ("/读取 /srv/test.log", "/srv/test.log"),
        ("/srv/foo/test.py", "/srv/foo/test.py"),
        ("/读取 周报.md", None),
        ("/帮助", None),
        ("/研究 分析 https://demo.org/abc/foo", None),
        ("分析 https://site.example/a/b", None),
        ("不要访问 /tmp/a.py", None),
        ("解释 /api/health 的用途", None),
        ("阅读 foo/bar.py", None),
    ],
)
def test_parse(text, expected):
    assert paths.parse(text) == expected


def test_resolve_and_isolation(tmp_path, monkeypatch):
    store = Store(tmp_path / "private")
    demo = tmp_path / "demo"
    demo.mkdir()
    source = demo / "sample.csv"
    source.write_text("a,b")
    (demo / "other.md").write_text("private")
    (demo / "link.md").symlink_to(source)
    (demo / ".env").write_text("private")
    copy = tmp_path / "copy"
    copy.mkdir()
    t = paths.from_message(store, f"请阅读{source}的内容")
    assert t.single and t.root == demo
    assert workspace.snapshot(t.root, copy, store.root, t.path.name) == {
        Path("sample.csv"): "a,b"
    }
    assert not (copy / "other.md").exists()
    assert paths.from_message(store, f"分析{demo}下的文件").path == demo
    for path in [
        "/",
        str(Path.home()),
        str(store.root),
        str(demo / "link.md"),
        str(demo / ".env"),
        str(demo / "missing"),
        "/proc/self/status",
        "../demo",
    ]:
        with pytest.raises(ValueError):
            paths.resolve(path, store.root)
    source.rename(demo / "previous.csv")
    source.write_text("new")
    with pytest.raises(ValueError):
        t.check(store.root)
    monkeypatch.setenv("LINGER_PI_PATHS", "0")
    with pytest.raises(ValueError):
        paths.resolve(str(source), store.root)
    store.db.close()


def test_mismatched_target_and_deny(tmp_path, monkeypatch):
    store = Store(tmp_path / "data")
    source = tmp_path / "demo.py"
    source.write_text("print(1)")

    async def check(client, get, post, wait):
        target = await post("projects/resolve", text=f"帮我看看 {source}")
        assert (
            target["single"] is None
            and target["key"] not in (await get("home"))["projects"]
        )
        missing = await post("projects/resolve", text=f"检查 {tmp_path}/absent.py")
        assert missing["single"] is None
        for text in ["普通问题", f"分析 {tmp_path}"]:
            res = await client.post(
                "chat",
                json=dict(
                    text=text,
                    project=target["key"],
                    provider="offline",
                    server_path=True,
                ),
            )
            assert res.status_code == 400
        assert not (await get("home"))["sessions"]

    asyncio.run(scenario(store.root, check))
    run = PiRun(store, 1, tmp_path, "b" * 32)
    run.path_target = paths.resolve(str(source), store.root)
    temp = tmp_path / "copy"
    temp.mkdir()
    (temp / "other.md").write_text("new")
    with pytest.raises(ValueError):
        asyncio.run(run.review(temp, {Path("demo.py"): "print(1)"}))
    assert not (tmp_path / "other.md").exists()
    store.db.close()
