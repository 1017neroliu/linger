"""自改发布日志。先持久化恢复点，再替换文件，核验通过后才提交。"""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import time

from cryptography.fernet import InvalidToken
from . import workspace


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def build(files):
    manifest = [(str(rel), digest(files[rel])) for rel in sorted(files)]
    return digest(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))


def location(store):
    folder = store.root / "recovery"
    folder.mkdir(exist_ok=True, mode=0o700)
    if folder.is_symlink():
        raise ValueError("恢复目录不可用")
    return folder


@contextmanager
def lock(store):
    fd = os.open(location(store), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("已有发布或恢复正在进行") from exc
        yield
    finally:
        os.close(fd)


def sync_dir(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def move(path, suffix):
    dest = path.with_suffix(suffix)
    path.replace(dest)
    sync_dir(path.parent)
    return dest


def prepare(run, changes, **metrics):
    key = secrets.token_hex(16)
    entry = dict(
        key=key,
        root=str(run.root),
        sid=run.sid,
        stamp=time.time(),
        reason=run.store.clean(getattr(run, "improve_reason", ""))[:240],
        files={
            str(rel): dict(old=old, new=digest(new))
            for rel, (old, new) in changes.items()
        },
        **metrics,
    )
    folder = location(run.store)
    data = run.store.cipher.encrypt(json.dumps(entry, ensure_ascii=False).encode())
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    path = folder / (key + ".pending")
    os.replace(f.name, path)
    sync_dir(folder)
    return path, entry


def load(store, path, allowed):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 12 * 1024**2:
        raise ValueError("恢复点不可用")
    try:
        data = json.loads(store.cipher.decrypt(path.read_bytes()))
        if (
            data["root"] != str(workspace.BASE)
            or data["key"] != path.stem
            or not data["files"]
        ):
            raise ValueError("恢复点与当前项目不一致")
        if not set(data["files"]) <= {str(rel) for rel in allowed}:
            raise ValueError("恢复范围已变化")
        return data
    except (InvalidToken, KeyError, TypeError) as exc:
        raise ValueError("恢复点校验失败") from exc


def available(store, entry):
    for name, record in entry["files"].items():
        text = workspace.current(workspace.BASE, Path(name), store.root)
        if text is None or digest(text) != record["new"]:
            return False
    return True


def apply(store, rel, old, new):
    workspace.apply(workspace.BASE, rel, store.root, old, new)
    target = workspace.BASE / rel
    with target.open("rb") as f:
        os.fsync(f.fileno())
    sync_dir(target.parent)
    if workspace.current(workspace.BASE, rel, store.root) != new:
        raise ValueError("文件回读与审核版本不符")


def undo(store, path, entry):
    conflicts = []
    for name, record in reversed(list(entry["files"].items())):
        rel = Path(name)
        try:
            current = workspace.current(workspace.BASE, rel, store.root)
            if current == record["old"]:
                continue
            if current is None or digest(current) != record["new"]:
                conflicts.append(name)
                continue
            apply(store, rel, current, record["old"])
        except (OSError, ValueError):
            conflicts.append(name)
    if conflicts:
        move(path, ".conflict")
        store.audit(
            entry["sid"], "恢复 " + entry["key"], "需人工核对：" + "、".join(conflicts)
        )
        raise ValueError(
            "未覆盖变化或不可写的文件，请人工核对：" + "、".join(conflicts)
        )
    move(path, ".restored")
    store.audit(entry["sid"], "恢复 " + entry["key"], "已恢复原版")


def recover(store, allowed):
    folder = store.root / "recovery"
    if not folder.exists():
        return
    try:
        with lock(store):
            for path in sorted(folder.glob("*.pending")):
                try:
                    entry = load(store, path, allowed)
                    if workspace.BASE not in workspace.projects(store.root).values():
                        raise ValueError("项目未授权")
                    undo(store, path, entry)
                    store.audit(None, "自改中断恢复", path.stem + " · 已回退")
                except (ValueError, OSError) as exc:
                    store.audit(
                        None,
                        "自改中断恢复",
                        path.stem + " · 需核对 " + type(exc).__name__,
                    )
    except (ValueError, OSError) as exc:
        store.audit(None, "自改中断恢复", "暂不可用 " + type(exc).__name__)
