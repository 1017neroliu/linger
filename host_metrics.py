"""只读采样 Linux 主机资源，结果只含使用率与容量。"""

import asyncio
import json
import shutil
from pathlib import Path

from pydantic import BaseModel, Field

from storage import now


class Thresholds(BaseModel):
    cpu: int = Field(85, ge=1, le=100)
    memory: int = Field(85, ge=1, le=100)
    disk: int = Field(90, ge=1, le=100)


NAMES = {"cpu": "CPU", "memory": "内存", "disk": "磁盘 /"}


def cpu_times():
    with Path("/proc/stat").open() as f:
        # guest 时间已包含在 user/nice 中，不重复计算。
        values = [int(x) for x in f.readline().split()[1:9]]
    return sum(values), values[3] + values[4]


def usage(used, total):
    if total <= 0:
        raise ValueError("资源采样不可用")
    return round(max(0, min(100, 100 * used / total)), 1)


def capacity(used, total, available):
    return (
        f"{used/2**30:.1f} / {total/2**30:.1f} GiB，剩余可用 {available/2**30:.1f} GiB"
    )


async def sample():
    try:
        total, idle = cpu_times()
        await asyncio.sleep(1)
        total2, idle2 = cpu_times()
        mem = {
            k: int(v.split()[0]) * 1024
            for k, v in (
                line.split(":", 1)
                for line in Path("/proc/meminfo").read_text().splitlines()
            )
            if k in ("MemTotal", "MemAvailable")
        }
        used = mem["MemTotal"] - mem["MemAvailable"]
        disk = shutil.disk_usage("/")
        return {
            "cpu": [
                usage(total2 - total - (idle2 - idle), total2 - total),
                "全核平均 · 采样 1 秒",
            ],
            "memory": [
                usage(used, mem["MemTotal"]),
                capacity(used, mem["MemTotal"], mem["MemAvailable"]),
            ],
            "disk": [
                usage(disk.used, disk.used + disk.free),
                capacity(disk.used, disk.total, disk.free),
            ],
        }
    except (OSError, IndexError, KeyError, ValueError) as exc:
        raise ValueError("无法读取主机资源，请检查 Linux /proc 和根分区") from exc


def configure(store, ident, settings):
    store.db.execute(
        "INSERT OR REPLACE INTO host_watches(job,cpu,memory,disk) VALUES(?,?,?,?)",
        (ident, settings.cpu, settings.memory, settings.disk),
    )
    store.db.execute(
        "UPDATE watches SET selector='@host',baseline=NULL WHERE job=?", (ident,)
    )
    store.db.execute("UPDATE jobs SET result='',due=0 WHERE id=?", (ident,))
    store.audit(None, f"巡检 #{ident}", "设置本机资源阈值")


def describe(metrics, limits):
    rows = ["| 资源 | 使用率 | 阈值 | 状态 | 采样详情 |", "|---|---:|---:|---|---|"]
    for k, label in NAMES.items():
        value, detail = metrics[k]
        state = "告警" if value >= limits[k] else "正常"
        rows.append(f"| {label} | {value:.1f}% | {limits[k]}% | {state} | {detail} |")
    return "\n".join(rows)


def finish(store, j, result):
    row = store.db.execute(
        "SELECT * FROM host_watches WHERE job=?", (j["id"],)
    ).fetchone()
    previous = json.loads(row["metrics"]) if row["metrics"] else {}
    current = j["metrics"]
    stamp = now()
    changes = []
    for k, label in NAMES.items():
        high = current[k][0] >= row[k]
        old = previous[k][0] if k in previous else None
        if high != (old is not None and old >= row[k]):
            before = f"{old:.1f}% → " if old is not None else ""
            changes.append(
                f"- {label} {'达到阈值' if high else '恢复正常'}：{before}{current[k][0]:.1f}%（阈值 {row[k]}%）"
            )
    store.db.execute(
        "UPDATE host_watches SET metrics=?,sampled=? WHERE job=?",
        (json.dumps(current, ensure_ascii=False), stamp, j["id"]),
    )
    store.db.execute("UPDATE watches SET baseline=? WHERE job=?", (result, j["id"]))
    if changes:
        item = store.notify(
            j["sid"],
            "巡检",
            j["text"],
            f"### 本机资源巡检 · {j['text']}\n\n{stamp}\n\n"
            + "\n".join(changes)
            + "\n\n"
            + result,
        )
        store.audit(j["sid"], f"巡检 #{j['id']}", "资源状态变化")
        return item
