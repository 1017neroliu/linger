"""服务停止后从私有资料库生成一致性快照。恢复只允许写入新目录。"""

import argparse
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from runtime import owner


def copy_private(source: Path, target: Path) -> None:
    source = source.resolve(strict=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    if target.resolve().is_relative_to(source):
        raise ValueError("快照应在原资料库之外")
    db = source / "linger.sqlite"
    with owner(source), tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        dest = Path(tmp) / "private"
        dest.mkdir(mode=0o700)
        for path in source.rglob("*"):
            if path.is_symlink():
                raise ValueError("私有快照不跟随软链接")
            rel = path.relative_to(source)
            if str(rel) in {
                ".service.lock",
                "linger.sqlite",
                "linger.sqlite-wal",
                "linger.sqlite-shm",
                "linger.sqlite-journal",
            }:
                continue
            if path.is_dir():
                (dest / rel).mkdir(mode=0o700)
            elif path.is_file():
                shutil.copyfile(path, dest / rel)
                (dest / rel).chmod(0o600)
            else:
                raise ValueError("请关闭服务并核对特殊文件")
        with closing(
            sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
        ) as src, closing(sqlite3.connect(dest / db.name)) as out:
            src.backup(out)
            if out.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("数据库完整性检查失败")
        (dest / db.name).chmod(0o600)
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        os.rename(dest, target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    copy_private(args.source, args.target)
