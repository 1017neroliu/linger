"""受控的单文件改进。测试与候选分开，恢复点仅存在本机私有目录。"""

import asyncio
import hashlib
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from fastapi import HTTPException
from pydantic import BaseModel, Field
from . import workspace, ui_review

FILES = ui_review.FILES | {
    Path("recall.py"),
    Path("memory/context.py"),
    Path("memory/semantic.py"),
}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def location(store):
    folder = store.root / "recovery"
    folder.mkdir(exist_ok=True, mode=0o700)
    if folder.is_symlink():
        raise ValueError("恢复目录不可用")
    return folder


async def sandbox(folder, quality=False):
    cmd = [
        "/usr/bin/bwrap",
        "--die-with-parent",
        "--new-session",
        "--unshare-all",
        "--clearenv",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
    ]
    for path in ["/usr", "/bin", "/lib", "/lib64"]:
        if Path(path).exists():
            cmd.extend(["--ro-bind", path, path])
    cmd += [
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(folder),
        "/project",
        "--ro-bind",
        str(workspace.BASE / ".venv/lib"),
        "/venv/lib",
        "--ro-bind",
        str(workspace.BASE / ".venv/pyvenv.cfg"),
        "/venv/pyvenv.cfg",
        "--symlink",
        "/usr/bin",
        "/venv/bin",
        "--chdir",
        "/project",
        "/usr/bin/prlimit",
        "--cpu=60",
        "--as=2147483648",
        "--fsize=16777216",
        "--",
        "/venv/bin/python3",
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "tests/test_memory_index.py",
        "tests/test_stage1.py",
    ]
    if quality:
        cmd[cmd.index("-m") :] = ["tests/memory_quality.py"]
        cmd[1:1] = ["--ro-bind", str(workspace.BASE / ".venv/models/bge"), "/model"]
        idx = cmd.index("--chdir")
        cmd[idx:idx] = [
            "--setenv",
            "LINGER_EMBED_DIR",
            "/model",
            "--setenv",
            "LINGER_EMBED_SHA256",
            "d3d76dc52b701810355cec322e44995db70ddedc7db7d98562dd1ee495869672",
            "--setenv",
            "PYTHONPATH",
            "/project",
            "--setenv",
            "OPENBLAS_NUM_THREADS",
            "1",
            "--setenv",
            "TOKENIZERS_PARALLELISM",
            "false",
        ]
    start = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        env={"PATH": "/usr/bin:/bin"},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    async def read():
        tail = b""
        while data := await proc.stdout.read(8192):
            tail = (tail + data)[-8192:]
        return await proc.wait(), tail.decode(errors="replace")

    try:
        code, summary = await asyncio.wait_for(read(), 90)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.communicate()
    if quality:
        if code:
            raise ValueError("隔离质量评估未通过，未写入。" + summary[-300:])
        return json.loads(summary)["hybrid"]
    if code or " passed" not in summary or " skipped" in summary:
        raise ValueError("固定回归未通过，未应用。" + summary[-8192:])
    return f"{summary.strip().splitlines()[-1]} · {time.monotonic()-start:.1f} 秒"


async def verify(folder):
    tests = await sandbox(folder)
    quality = await sandbox(folder, True)
    counts = quality["counts"]
    return dict(
        回归=tests,
        命中=sum(
            v
            for k, v in counts.items()
            if k.startswith(("direct", "archive", "paraphrase"))
        ),
        正确拒答=sum(
            v
            for k, v in counts.items()
            if k.startswith(("absent", "private", "excluded"))
        ),
        P95毫秒=quality["p95_ms"],
    )


async def evaluate(run, temp, originals):
    if run.root != workspace.BASE:
        raise ValueError("自我改进仅支持灵儿自身")
    changes = []
    for path in temp.rglob("*"):
        if path.is_dir():
            continue
        rel = path.relative_to(temp)
        new = workspace.current(temp, rel, run.store.root)
        if new != originals.get(rel):
            changes.append((rel, new))
    if not changes:
        run.record("tool", "仅提出建议，没有候选变更")
        return
    if (
        len(changes) != 1
        or changes[0][0] not in FILES
        or changes[0][0] not in originals
    ):
        raise ValueError("只允许改动一个已支持的记忆模块或界面样式文件")
    rel, new = changes[0]
    old = originals[rel]
    patch = workspace.diff(rel, old, new)
    if len(patch) > 64000 or run.store.clean(patch) != patch:
        raise ValueError("差异过大或包含敏感内容")
    ui = rel in ui_review.FILES
    await run.approve(
        "pi_verify",
        文件=str(rel),
        范围="断网静态页面对比桌面和手机截图，检查布局。应用前另行确认。"
        if ui
        else "在断网只读副本中运行原版和候选版记忆、阶段一测试。测试通过后另行审批差异。",
    )
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for name, text in originals.items():
            (base / name).parent.mkdir(parents=True, exist_ok=True)
            (base / name).write_bytes(text.encode())
        preview = {}
        if ui:
            images = await ui_review.render(base)
            (base / rel).write_bytes(new.encode())
            after = await ui_review.render(base)
            if images == after:
                raise ValueError("当前静态预览未检测到变化，未应用")
            preview = {"界面预览": images + after}
            baseline = candidate = {"布局": "桌面与手机静态检查通过"}
        else:
            run.record("tool", "Pi · 固定基线回归")
            baseline = await verify(base)
            (base / rel).write_bytes(new.encode())
            run.record("tool", "Pi · 候选回归")
            candidate = await verify(base)
            if (
                candidate["命中"] < max(54, baseline["命中"])
                or candidate["正确拒答"] < max(57, baseline["正确拒答"])
                or candidate["P95毫秒"] > max(100, baseline["P95毫秒"] * 2)
            ):
                raise ValueError(
                    "候选质量未达标或相对基线退化，未写入。" + str(candidate)
                )
    await run.approve(
        "pi_edit",
        文件=str(rel),
        原版=baseline,
        候选=candidate,
        **preview,
        说明="仅静态首页截图。确认将修改样式文件，验证失败自动尝试回滚。"
        if ui
        else "合成语料命中与正确拒答各 60 题，不能证明真实效果提升。确认后保存恢复点并写入，不自动重启。",
        变更=patch,
    )
    for path, value in originals.items():
        if workspace.current(run.root, path, run.store.root) != value:
            raise ValueError("基线已发生变化，请重新评估")
    key = secrets.token_hex(16)
    path = location(run.store) / (key + ".json")
    with path.open("x") as f:
        os.chmod(path, 0o600)
        json.dump(
            dict(
                file=str(rel),
                reason=run.store.clean(getattr(run, "improve_reason", ""))[:240],
                old=old,
                new=digest(new),
                stamp=time.time(),
                baseline=baseline,
                candidate=candidate,
            ),
            f,
        )
        f.flush()
        os.fsync(f.fileno())
    if ui:

        async def check():
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                for name in ui_review.FILES | {Path("web/index.html")}:
                    value = workspace.current(run.root, name, run.store.root)
                    if value != (new if name == rel else originals[name]):
                        raise ValueError("页面版本已变化")
                    (folder / name).parent.mkdir(exist_ok=True, parents=True)
                    (folder / name).write_bytes(value.encode())
                if await ui_review.render(folder) != after:
                    raise ValueError("应用后画面与确认稿不一致")

        await ui_review.publish(run, rel, old, new, check)
        run.send("refresh_style", str(rel.name))
    else:
        workspace.apply(run.root, rel, run.store.root, old, new)
    run.store.audit(run.sid, "自我改进 " + key, "已应用")
    run.record("tool", f"Pi · 已写入 {rel} · 恢复点 {key}")


class Restore(BaseModel):
    key: str = Field(pattern="^[0-9a-f]{32}$")
    version: str = Field(pattern="^[0-9a-f]{64}$")


def routes(app, store, active):
    @app.get("/api/recovery")
    async def listing():
        result = []
        for path in location(store).glob("*.json"):
            if path.is_symlink():
                continue
            try:
                entry = json.loads(path.read_text())
                rel = Path(entry["file"])
                if rel not in FILES:
                    continue
                current = workspace.current(workspace.BASE, rel, store.root)
                result.append(
                    dict(
                        key=path.stem,
                        file=str(rel),
                        reason=store.clean(entry.get("reason", ""))[:240],
                        stamp=entry["stamp"],
                        candidate=str(entry["candidate"]),
                        version=entry["new"],
                        available=current is not None
                        and digest(current) == entry["new"],
                    )
                )
            except (OSError, ValueError, KeyError):
                continue
        return result

    @app.post("/api/recovery")
    async def restore(r: Restore):
        path = location(store) / (r.key + ".json")
        if (
            active
            or path.is_symlink()
            or not path.is_file()
            or workspace.BASE not in workspace.projects(store.root).values()
        ):
            raise HTTPException(409, "恢复点不可用、项目未授权或正在工作")
        entry = json.loads(path.read_text())
        rel = Path(entry["file"])
        if rel not in FILES:
            raise HTTPException(409, "范围已变化")
        current = workspace.current(workspace.BASE, rel, store.root)
        if current is None or digest(current) != r.version or r.version != entry["new"]:
            raise HTTPException(409, "已有后续编辑，停止回退")
        workspace.apply(workspace.BASE, rel, store.root, current, entry["old"])
        path.rename(path.with_suffix(".restored"))
        store.audit(None, "恢复 " + r.key, "已恢复文件，未重启服务")
        return True
