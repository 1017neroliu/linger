"""临时 HOME 模拟服务器下载目录，测试只读访问及隔离。"""

import asyncio
import json
import zipfile

import pytest
from pi_bridge import paths, preview, workspace
from test_stage3 import scenario


@pytest.mark.parametrize(
    "text,expected",
    [
        ("帮我读/home/transwarp/Downloads下的文件。", "/home/transwarp/Downloads"),
        ("/home/transwarp/Downloads，列出文件", "/home/transwarp/Downloads"),
        ("列出下载目录下的文件", "~/Downloads"),
        ("读一下下载文件夹里的周报.docx", "~/Downloads/周报.docx"),
        (
            "读取 /home/transwarp/Downloads 下的「测试 1.md」",
            "/home/transwarp/Downloads/测试 1.md",
        ),
        (
            "读取/home/transwarp/Downloads/测试.txt的内容",
            "/home/transwarp/Downloads/测试.txt",
        ),
        ("读取周报.md", "周报.md"),
        ("/读取 「示例 1.md」", "示例 1.md"),
        ("读取「/tmp/我存下的周报.md」", "/tmp/我存下的周报.md"),
    ],
)
def test_downloads_intent(text, expected):
    assert paths.read_intent(text)[1] == expected


def test_list_then_read_only_shown(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (folder / "工作 周报.md").write_text("本机文件内容")
    (folder / "大文件.log").write_text("开头" + "你" * 400000 + "结尾")
    (folder / "链接.md").symlink_to(folder / "工作 周报.md")
    (folder / "secret.txt").write_text("不要展示")
    (folder / "图片.png").write_bytes(b"\0")
    with zipfile.ZipFile(folder / "报告.docx", "w") as z:
        z.writestr("word/document.xml", "<doc><p><t>测试报告</t></p></doc>")

    async def check(client, get, post, wait):
        app = client._transport.app

        async def ask(text, sid=0, accept=True):
            task = asyncio.create_task(
                client.post(
                    "chat",
                    json=dict(
                        provider="openai",
                        text=text,
                        unified=True,
                        auto_route=True,
                        sid=sid,
                    ),
                )
            )
            for _ in range(100):
                runs = app.state.active_chats
                if runs and (pending := next(iter(runs.values())).pending):
                    await post("decision", token=next(iter(pending)), accept=accept)
                    break
                if task.done():
                    break
                await asyncio.sleep(0.01)
            res = await asyncio.wait_for(task, 3)
            res.raise_for_status()
            events = [json.loads(line) for line in res.text.splitlines()]
            assert [e["value"]["tool"] for e in events if e["kind"] == "approval"] == [
                "path_check"
            ]
            return events[0]["value"], "".join(
                e["value"] for e in events if e["kind"] == "text"
            )

        sid, listing = await ask("列出下载目录下的文件")
        assert all(
            name in listing for name in ("工作 周报.md", "大文件.log", "报告.docx")
        )
        assert all(
            name not in listing
            for name in ("链接.md", "secret.txt", "图片.png", "本机文件内容")
        )
        assert "本机文件内容" in (await ask("/读取 「工作 周报.md」", sid))[1]
        assert "测试报告" in (await ask("读取报告.docx", sid))[1]
        assert "测试报告" not in (await ask("读取报告.docx"))[1]
        assert not (await ask("读取报告.docx", sid, False))[1]
        body = (await ask("读取 ~/Downloads/大文件.log的内容", sid))[1]
        assert "开头" in body and "结尾" not in body and "仅显示前 5000 字" in body
        assert not await post("recall", query="本机文件内容")
        assert not app.state.discovery.store.session_roots

    asyncio.run(scenario(tmp_path / "private", check))


@pytest.mark.parametrize(
    "suffix,parts,expected",
    [
        (
            ".xlsx",
            {
                "xl/worksheets/sheet1.xml": '<sheet><row><c t="s"><v>0</v></c><c><v>42</v></c></row></sheet>',
                "xl/sharedStrings.xml": "<strings><si><t>报价</t></si></strings>",
            },
            "报价\t42",
        ),
        (
            ".pptx",
            {
                "ppt/slides/slide1.xml": '<s xmlns:a="urn:example"><a:p><a:t>汇报</a:t></a:p></s>'
            },
            "汇报",
        ),
    ],
)
def test_office_local_only(tmp_path, suffix, parts, expected):
    path = tmp_path / ("report" + suffix)
    data = tmp_path / "private"
    with zipfile.ZipFile(path, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
        z.writestr("unrelated", "x" * 600000)
    with pytest.raises(ValueError):
        paths.resolve(str(path), data)
    assert not workspace.allowed(path.relative_to(tmp_path))
    assert expected in preview.read(paths.resolve(str(path), data, local_preview=True))


def test_preview_limits(tmp_path):
    path = tmp_path / "report.docx"
    data = tmp_path / "private"
    for body in ("<!DOCTYPE doc><doc/>", "x" * (preview.MAX_XML + 1)):
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("word/document.xml", body)
        with pytest.raises(ValueError):
            preview.read(paths.resolve(str(path), data, local_preview=True))
    for name in ("secret.docx", ".private.xlsx", "password.pptx"):
        target = tmp_path / name
        target.touch()
        with pytest.raises(ValueError):
            paths.resolve(str(target), data, local_preview=True)
