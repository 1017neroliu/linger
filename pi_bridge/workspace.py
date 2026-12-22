"""将授权目录中的源码复制到空目录，审批后只写回已核对的文本。"""

import difflib
import hashlib
import os
import stat
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
LIMIT = 512 * 1024
SKIP = {
    "data",
    "vendor",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    "venv",
    "target",
    "reports",
    "secrets",
    "credentials",
}
SUFFIXES = set(
    "py pyi js jsx mjs cjs ts tsx vue svelte html css scss less go mod rs java kt scala c h cc cpp hpp cs rb php swift sh bash sql md rst txt json toml yaml yml xml gradle proto csv tsv log ini cfg conf properties jsonl ndjson env.example ipynb adoc sqlx dockerfile lock".split()
)


def projects(data: Path) -> dict[str, Path]:
    result = {}
    for entry in os.getenv("LINGER_PI_PROJECTS", str(BASE)).split(os.pathsep):
        path = Path(entry).expanduser()
        if not path.is_absolute() or not path.is_dir():
            continue
        path = path.resolve()
        if path in (Path("/"), Path.home()) or path.is_relative_to(data.resolve()):
            continue
        result[hashlib.sha256(os.fsencode(path)).hexdigest()[:16]] = path
    return result


def allowed(rel: Path) -> bool:
    if rel.is_absolute() or any(
        p.startswith(".") or p.lower() in SKIP for p in rel.parts
    ):
        return False
    if any(
        word in rel.name.lower()
        for word in (
            "secret",
            "credential",
            "password",
            "token.json",
            "auth.json",
            "passwd",
            "shadow",
            "password",
            "keyring",
            "kubeconfig",
        )
    ):
        return False
    return (
        rel.name
        in {
            "Dockerfile",
            "Makefile",
            "README",
            "LICENSE",
            "Jenkinsfile",
            "CMakeLists.txt",
        }
        or rel.suffix[1:].lower() in SUFFIXES
    )


def current(root, rel, data):
    path = root / rel
    if (
        not allowed(rel)
        or path.resolve() != path
        or path.is_relative_to(data.resolve())
        or not root.is_dir()
    ):
        raise ValueError("路径不在允许范围内")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
        raise ValueError("仅支持 512 KiB 以内的普通源码文件")
    raw = path.read_bytes()
    if b"\0" in raw or b"PRIVATE " + b"KEY-----" in raw:
        raise ValueError("跳过非文本或私钥文件")
    return raw.decode("utf-8")


def snapshot(
    root: Path, temp: Path, data: Path, single: str | None = None
) -> dict[Path, str]:
    if single is not None:
        rel = Path(single)
        if rel.name != single:
            raise ValueError("文件名无效")
        text = current(root, rel, data)
        if text is None:
            raise ValueError("服务器文件已不存在")
        (temp / rel).write_bytes(text.encode())
        return {rel: text}
    originals = {}
    size = 0
    for folder, dirs, files in os.walk(root):
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith((".", "linger-project-"))
            and d.lower() not in SKIP
            and Path(folder, d) != data.resolve()
            and Path(folder, d) != temp
        ]
        for name in files:
            rel = Path(folder, name).relative_to(root)
            try:
                text = current(root, rel, data)
            except (OSError, ValueError):
                continue
            if text is None:
                continue
            size += len(text.encode())
            if size > 32 * 1024**2 or len(originals) >= 5000:
                raise ValueError("项目超过 5000 个文件或 32 MiB，请配置更小的项目目录")
            originals[rel] = text
            (temp / rel).parent.mkdir(parents=True, exist_ok=True)
            (temp / rel).write_bytes(text.encode())
    return originals


def diff(rel, old, new):
    lines = difflib.unified_diff(
        (old or "").splitlines(True),
        new.splitlines(True),
        "/dev/null" if old is None else str(rel),
        str(rel),
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ 文件末尾无换行\n"
        for line in lines
    )


def apply(root: Path, rel: Path, data: Path, old: str | None, new: str) -> None:
    path = root / rel
    if current(root, rel, data) != old:
        raise ValueError(f"{rel} 在任务期间已变化，已取消写入")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(new.encode())
            f.flush()
            if old is None:
                os.link(temporary, path)
            else:
                os.chmod(temporary, path.stat().st_mode & 0o777)
                os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
