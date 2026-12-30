"""在隔离验收中使用当前解释器，仅读取解释器、标准库与虚拟环境依赖。"""

import sys
from pathlib import Path


def mounts() -> list[str]:
    env = Path(sys.prefix)
    binary = Path(sys.executable).resolve()
    base = Path(sys.base_prefix)
    args = []
    if not binary.is_relative_to("/usr"):
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        for path in (
            binary,
            base / "lib" / version,
            *base.glob(f"lib/lib{version}.so*"),
        ):
            args.extend(["--ro-bind", str(path), str(path)])
    return args + [
        "--ro-bind",
        str(env / "lib"),
        "/venv/lib",
        "--ro-bind",
        str(env / "pyvenv.cfg"),
        "/venv/pyvenv.cfg",
        "--dir",
        "/venv/bin",
        "--symlink",
        str(binary),
        "/venv/bin/python3",
    ]
