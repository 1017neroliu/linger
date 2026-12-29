"""受控的记忆模块和样式改进。测试与候选分开，恢复点仅存在本机私有目录。"""

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from fastapi import HTTPException
from pydantic import BaseModel, Field
from . import workspace, ui_review, releases, runtime_review
from .releases import digest, location
from core import quality_gate

FILES = ui_review.FILES | {
    Path("recall.py"),
    Path("memory/context.py"),
    Path("memory/semantic.py"),
}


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


def validate_baseline(run, originals):
    if (
        run.root != workspace.BASE
        or workspace.BASE not in workspace.projects(run.store.root).values()
    ):
        raise ValueError("项目授权已变化，请重新评估")
    for path, value in originals.items():
        if workspace.current(run.root, path, run.store.root) != value:
            raise ValueError("基线已发生变化，请重新评估")


def snapshot(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode())


async def evaluate(run, temp, originals):
    try:
        await _evaluate(run, temp, originals)
    except BaseException as exc:
        run.store.audit(
            run.sid,
            "自改终止",
            type(exc).__name__
            + (
                " · " + run.store.clean(str(exc).splitlines()[0])[:120]
                if isinstance(exc, ValueError) and str(exc)
                else ""
            ),
        )
        raise


async def _evaluate(run, temp, originals):
    if run.root != workspace.BASE:
        raise ValueError("自我改进仅支持灵儿自身")
    changes = {}
    seen = set()
    for path in sorted(temp.rglob("*")):
        if path.is_symlink():
            raise ValueError("候选包含链接，未应用")
        if path.is_dir():
            continue
        rel = path.relative_to(temp)
        seen.add(rel)
        new = workspace.current(temp, rel, run.store.root)
        if new != originals.get(rel):
            if rel not in FILES or rel not in originals or new is None:
                raise ValueError("仅允许修改支持范围内的已有文件")
            changes[rel] = (originals[rel], new)
    if set(originals) - seen:
        raise ValueError("候选删除了文件，未应用")
    if not changes:
        run.record("tool", "仅提出建议，没有候选变更")
        return
    ui = set(changes) <= ui_review.FILES
    if not ui and len(changes) != 1:
        raise ValueError("记忆模块每次仅允许修改一个文件，不可与样式混合")
    patch = "\n".join(
        workspace.diff(rel, old, new) for rel, (old, new) in changes.items()
    )
    if len(patch) > 64000 or run.store.clean(patch) != patch:
        raise ValueError("差异过大或包含敏感内容")
    files = "、".join(map(str, changes))
    updated = {**originals, **{rel: pair[1] for rel, pair in changes.items()}}
    before, after = releases.build(originals), releases.build(updated)
    await run.approve(
        "pi_verify",
        文件=files,
        原版指纹=before,
        候选指纹=after,
        范围="断网启动原版和候选临时实例，检查明暗主题、桌面和手机交互、输入与审批控件。写回前另行确认。"
        if ui
        else "断网启动原版和候选临时实例，运行浏览器交互、隔离回归与记忆评估。写回前另行确认。",
    )
    preview = {}
    runtime = (run.root / "app.py").exists()
    if runtime and Path("app.py") not in originals:
        raise ValueError("项目快照缺少后端入口，不能执行运行态验收")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        snapshot(base, originals)
        if runtime:
            runtime_review.add_assets(base, run.root)
            run.record("tool", "Pi · 原版独立实例与浏览器验收")
            baseline_live = await runtime_review.verify(base)
        if ui:
            images = await ui_review.render(base)
            snapshot(base, {rel: updated[rel] for rel in changes})
            frames = await ui_review.render(base)
            if ui_review.equivalent(images, frames):
                raise ValueError("当前预览未检测到变化，未应用")
            preview = {"界面预览": images + frames}
            baseline = candidate = {"布局": "双主题桌面和手机检查通过"}
        else:
            run.record("tool", "Pi · 固定基线回归")
            baseline = await verify(base)
            snapshot(base, {rel: updated[rel] for rel in changes})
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
        if runtime:
            run.record("tool", "Pi · 候选独立实例与浏览器验收")
            candidate_live = await runtime_review.verify(base)
            baseline = dict(baseline, 运行态=baseline_live)
            candidate = dict(candidate, 运行态=candidate_live)
    managed = os.getenv("LINGER_MANAGED") == "1"
    report = quality_gate.assess(run.root, before, after)
    await run.approve(
        "pi_edit",
        文件=files,
        原版=baseline,
        候选=candidate,
        独立评估=report,
        原版指纹=before,
        候选指纹=after,
        **preview,
        说明="仅暂存此候选版本。在改进与恢复中另行确认灰度启动，当前服务不变。"
        if managed
        else "预览首页和合成审批页。整批写入后复验画面，失败时自动尝试回滚。"
        if ui
        else "合成语料命中与正确拒答各 60 题。确认后写入并回读校验，不自动重启。",
        变更=patch,
    )
    with releases.lock(run.store):
        if any(
            any(location(run.store).glob(pattern))
            for pattern in ("*.pending", "*.requested", "*.trial", "*.rollback")
        ):
            raise ValueError("仍有待恢复的发布，请先核对")
        validate_baseline(run, originals)
        if quality_gate.assess(run.root, before, after) != report:
            raise ValueError("验收结果已变化，请重新评估")
        path, entry = releases.prepare(
            run,
            changes,
            baseline=baseline,
            candidate=candidate,
            report=report,
            before=before,
            version=after,
            staged={str(rel): new for rel, (_, new) in changes.items()}
            if managed
            else {},
        )
        if managed:
            releases.move(path, ".staged")
            run.store.audit(run.sid, "自改暂存 " + entry["key"], files)
            run.record(
                "tool",
                "Pi · 已暂存候选，尚未上线。请在任务中心 → 改进与恢复中核对灰度启动。",
            )
            return
        try:
            for rel, (old, new) in changes.items():
                releases.apply(run.store, rel, old, new)
            if ui:
                with tempfile.TemporaryDirectory() as tmp:
                    folder = Path(tmp)
                    validate_baseline(run, updated)
                    snapshot(
                        folder,
                        {
                            name: updated[name]
                            for name in ui_review.INPUTS
                            if name in updated
                        },
                    )
                    if not ui_review.equivalent(await ui_review.render(folder), frames):
                        raise ValueError("应用后画面与确认稿不一致")
            validate_baseline(run, updated)
            if quality_gate.assess(run.root, before, after) != report:
                raise ValueError("发布期间验收结果发生变化")
            releases.move(path, ".release")
        except BaseException:
            releases.undo(run.store, path, entry)
            run.store.audit(run.sid, "自改验证失败", "已自动回滚 " + files)
            raise
        finally:
            for rel in changes:
                if ui:
                    run.send("refresh_style", rel.name)
    run.store.audit(run.sid, "自我改进 " + entry["key"], "已应用 " + files)
    run.record("tool", f"Pi · 已写入 {files} · 恢复点 {entry['key']}")


class Restore(BaseModel):
    key: str = Field(pattern="^[0-9a-f]{32}$")
    version: str = Field(pattern="^[0-9a-f]{64}$")


def routes(app, store, active):
    @app.get("/api/recovery")
    async def listing():
        result = []
        from . import canary

        for suffix in (
            ".release",
            ".pending",
            ".conflict",
            ".restored",
            ".trial",
            ".requested",
            ".rollback",
            ".staged",
        ):
            for path in location(store).glob("*" + suffix):
                try:
                    entry = releases.load(store, path, FILES)
                    result.append(
                        dict(
                            key=path.stem,
                            file="、".join(entry["files"]),
                            files=list(entry["files"]),
                            reason=store.clean(entry["reason"]),
                            stamp=entry["stamp"],
                            version=entry["version"],
                            candidate=str(entry["candidate"]),
                            baseline=entry["baseline"],
                            before=entry["before"],
                            quality=entry["report"],
                            status={
                                ".release": "已发布",
                                ".staged": "待灰度确认",
                                ".trial": "灰度观察中",
                                ".requested": "等待灰度预检",
                                ".rollback": "等待服务回退",
                                ".pending": "待恢复",
                                ".conflict": "需人工核对",
                                ".restored": "已回退",
                            }[suffix],
                            managed=os.getenv("LINGER_MANAGED") == "1",
                            canary=suffix == ".staged"
                            and canary.eligible(store, entry),
                            available=suffix == ".release"
                            and releases.available(store, entry),
                        )
                    )
                except (OSError, ValueError, KeyError):
                    continue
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
        return sorted(result, key=lambda item: item["stamp"], reverse=True)

    @app.post("/api/recovery")
    async def restore(r: Restore):
        release = location(store) / (r.key + ".release")
        if release.exists():
            try:
                with releases.lock(store):
                    if (
                        active
                        or workspace.BASE not in workspace.projects(store.root).values()
                    ):
                        raise ValueError("项目未授权或正在工作")
                    entry = releases.load(store, release, FILES)
                    if r.version != entry["version"] or not releases.available(
                        store, entry
                    ):
                        raise ValueError("版本已变化，未回滚任何文件")
                    if os.getenv("LINGER_MANAGED") == "1":
                        if any(
                            any(location(store).glob(pattern))
                            for pattern in (
                                "*.trial",
                                "*.requested",
                                "*.rollback",
                                "*.pending",
                            )
                        ):
                            raise ValueError("已有发布或恢复正在进行")
                        releases.move(release, ".rollback")
                        store.audit(None, "服务回退申请 " + r.key, "等待空闲检查")
                        return True
                    releases.undo(store, releases.move(release, ".pending"), entry)
                    return True
            except (ValueError, OSError) as exc:
                raise HTTPException(
                    409,
                    str(exc)
                    if isinstance(exc, ValueError)
                    else "回滚失败，请核对恢复记录",
                ) from exc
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
