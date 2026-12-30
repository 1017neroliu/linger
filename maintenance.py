"""本机只读检查、版本迁移及口令加密的逻辑备份。"""

import argparse
import base64
import getpass
import json
import os
import re
import sqlite3
import subprocess
import stat
import tempfile
from pathlib import Path
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
import discovery
from core import workflows, experience, execution, conversation, continuity as progress
from jobs import Jobs
from storage import Store, atomic

ROOT = Path(os.environ.get("LINGER_DATA", Path(__file__).parent / "data"))
MAGIC = b"LINGER4\0"
LIMIT = 64 * 1024 * 1024


# 仅排除供应商加密元数据中的非独立子串，其他字段仍逐一核对。
CREDENTIAL = re.compile(
    rb"""(?i)sk-[\w-]{8,}|xoxb-[\w-]{8,}|(?:api[_-]?key|password|access_token|bot_token)\s*["']?\s*[:=]\s*["']?[\w-]{6,}"""
)


def encrypted_payload(value):
    # 仅识别供应商使用的 Fernet 封装结构，不持有解密密钥，也不判断签名真伪。
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-zA-Z0-9_-]{98,}={0,2}", value
    ):
        return False
    try:
        packet = base64.b64decode(value, altchars=b"-_", validate=True)
    except ValueError:
        return False
    return (
        packet[0] == 128
        and len(packet) >= 73
        and (len(packet) - 57) % 16 == 0
        and not re.search(r"(?i)(?<![a-z0-9_])(?:sk-|xoxb-)", value)
    )


def session_risk(raw):
    if not CREDENTIAL.search(raw):
        return False
    try:
        row = json.loads(raw)
        message = row.get("message") if isinstance(row, dict) else None
        if not isinstance(message, dict) or message.get("role") != "assistant":
            return True
        for item in message.get("content", []):
            if (
                not isinstance(item, dict)
                or item.get("type") != "thinking"
                or not isinstance(item.get("thinkingSignature"), str)
            ):
                continue
            try:
                signature = json.loads(item["thinkingSignature"])
            except ValueError:
                continue
            if not isinstance(signature, dict):
                continue
            opaque = signature.get("encrypted_content")
            if encrypted_payload(opaque):
                signature.pop("encrypted_content")
                item["thinkingSignature"] = signature
        return bool(CREDENTIAL.search(json.dumps(row, ensure_ascii=False).encode()))
    except (ValueError, TypeError, RecursionError):
        return True


def pi_check(root):
    folder = Path(root) / "pi"
    if not folder.is_dir() or folder.is_symlink():
        return "Pi 会话日志 · 无可检查的本地目录"
    modes = set()
    risk = encrypted = False
    for file in folder.glob("*.jsonl"):
        if file.is_symlink() or not file.is_file():
            continue
        modes.add(format(stat.S_IMODE(file.stat().st_mode), "04o"))
        with file.open("rb") as stream:
            for line in stream:
                if session_risk(line):
                    risk = True
                elif CREDENTIAL.search(line):
                    encrypted = True
    tracking = "未核实"
    try:
        repo = Path(__file__).resolve().parent
        relative = folder.resolve().relative_to(repo).as_posix()

        def tracked(*args):
            return bool(
                subprocess.check_output(
                    ["git", "-C", str(repo), *args, "--", relative],
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                )
            )

        tracking = (
            "已跟踪"
            if tracked("ls-files")
            else "历史曾跟踪"
            if tracked("log", "--all", "-1", "--format=%H")
            else "当前与可见历史均未跟踪"
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    migration = (
        "疑似明文，待本机核对。迁移与旧副本清除尚未确认，若有效需轮换"
        if risk
        else "未检出独立明文凭据，未迁移，无已确认旧明文副本需清除，无此项轮换依据"
    )
    if encrypted:
        migration += " · 已区分助手加密元数据内部的格式命中"
    return f'Pi 会话日志 · 目录 {stat.S_IMODE(folder.stat().st_mode):04o} · 文件 {"、".join(sorted(modes)) or "无"} · 版本库 {tracking} · 应用逻辑备份不含会话日志，外部副本未知 · {migration}'


def inspect(root):
    root = Path(root)
    issues = []
    if root.is_symlink() or not (root / "linger.sqlite").is_file():
        return ["请指定真实的灵儿数据目录"]

    def check(p):
        label = (
            "数据目录"
            if p == root
            else "Pi 会话目录或文件"
            if "pi" in p.relative_to(root).parts
            else str(p.relative_to(root))
        )
        if p.is_symlink():
            issues.append(label + " 存在软链接，请移除链接并恢复本地副本")
            return
        if p.stat().st_mode & 0o077:
            issues.append(
                label + " 权限过宽，请设为 " + ("700" if p.is_dir() else "600")
            )
        if p.is_dir():
            for child in p.iterdir():
                check(child)
        elif (
            p.is_file()
            and p.suffix not in (".sqlite", ".key")
            and "attachments" not in p.relative_to(root).parts
        ):
            if "auth.json" in p.name.lower():
                issues.append(
                    label + " 凭据文件名命中，未读取内容。核对来源、权限和存储方式"
                )
                return
            with p.open("rb") as f:
                if p.parent == root / "pi" and p.suffix == ".jsonl":
                    if any(session_risk(line) for line in f):
                        issues.append("Pi 会话日志存在疑似明文凭据，请在本机核对")
                elif CREDENTIAL.search(f.read(1048576)):
                    issues.append(
                        label
                        + " 内容特征命中，疑似明文凭据。请在本机核对是否为示例，若确为凭据请迁移并轮换"
                    )

    check(root)
    if (root / "linger.sqlite").is_symlink():
        return issues
    db = sqlite3.connect(
        (root / "linger.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    )
    try:
        if not (root / "vault.key").is_file() or (root / "vault.key").is_symlink():
            return issues + ["请恢复本机 vault.key"]
        try:
            cipher = Fernet((root / "vault.key").read_bytes())
        except ValueError:
            return issues + ["主密钥格式异常，请恢复原 vault.key"]
        urls = [url for (url,) in db.execute("SELECT base_url FROM config WHERE provider='openai'")]
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='model_profiles'"
        ).fetchone():
            urls += [
                url
                for (url,) in db.execute(
                    "SELECT base_url FROM model_profiles WHERE kind='openai'"
                )
            ]
        for url in urls:
            if not re.fullmatch(r"https://[^@?#\s]+", url):
                issues.append("模型地址异常，请恢复可信 HTTPS 地址")
        queries = ["SELECT secret FROM config WHERE secret!=''"]
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='rerank_profiles'").fetchone():
            queries.append("SELECT secret FROM rerank_profiles WHERE secret!=''")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='embedding_profiles'").fetchone():
            queries.append("SELECT secret FROM embedding_profiles WHERE secret!=''")
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='model_profiles'"
        ).fetchone():
            queries.append("SELECT secret FROM model_profiles WHERE secret!=''")
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='integrations'"
        ).fetchone():
            queries.append("SELECT value FROM integrations")
        for sql in queries:
            for (value,) in db.execute(sql):
                try:
                    cipher.decrypt(value)
                except Exception:
                    issues.append("凭据未加密或密钥不匹配，请恢复主密钥或重新配置")
        for (endpoint,) in db.execute("SELECT endpoint FROM servers WHERE ok=1"):
            if endpoint.startswith(("http:", "https:")) and not endpoint.startswith(
                "http://127.0.0.1:"
            ):
                issues.append("请核实并移除非回环 MCP 地址")
    finally:
        db.close()
    return issues


def tables(db):
    return [
        x[0]
        for x in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT GLOB 'recall_*' AND name NOT IN ('decision_events','decision_sources','help_turns','help_evidence','source_trials','linger_migrations','task_checkpoints','task_recovery','recipe_usage','recipe_dismissed','improvement_tasks')"
        )
    ]


def vault(password, salt):
    if len(password) < 12:
        raise ValueError("备份口令至少 12 位")
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def export(store, password, include=False):
    salt = os.urandom(16)
    box = vault(password, salt)
    files = {}
    size = 0
    for root in [store.memory, store.workspace, store.attachment_dir]:
        if root.is_symlink():
            raise ValueError("非法备份路径")
        for path in root.rglob("*"):
            if path.is_symlink():
                raise ValueError("备份不支持软链接")
            if path.is_dir():
                continue
            size += path.stat().st_size
            if size > LIMIT or not path.is_file():
                raise ValueError("文件过大或类型不支持")
            files[path.relative_to(store.root).as_posix()] = base64.b64encode(
                path.read_bytes()
            ).decode()
    db = store.db
    data = {}
    db.execute("BEGIN")
    try:
        for name in tables(db):
            if name == "integrations" and not include:
                continue
            data[name] = store.rows(f'SELECT * FROM "{name}"')
        for row in data["config"]:
            if not include:
                row["secret"] = ""
        for row in data.get("model_profiles", []) + data.get("rerank_profiles", []) + data.get("embedding_profiles", []):
            if not include:
                row["secret"] = ""
    finally:
        db.rollback()
    key = (store.root / "vault.key").read_text() if include else ""
    payload = json.dumps(
        dict(data=data, files=files, key=key), ensure_ascii=False
    ).encode()
    if len(payload) > LIMIT:
        raise ValueError("备份数据超过 64 MiB")
    return MAGIC + salt + box.encrypt(payload)


def restore(blob, password, target, *, ledger=()):
    if not blob.startswith(MAGIC) or len(blob) > 96 * 1024 * 1024:
        raise ValueError("无效备份")
    doc = json.loads(vault(password, blob[8:24]).decrypt(blob[24:]))
    target = Path(target).absolute()
    if target.exists() or target.is_symlink():
        raise ValueError("只能恢复到不存在的新目录")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        root = Path(tmp) / "restored"
        root.mkdir(mode=0o700)
        if doc["key"]:
            atomic(root / "vault.key", doc["key"])
        store = Store(root)
        db = store.db
        try:
            Jobs(store)
            discovery.init(store)
            data = doc["data"]
            allowed = set(tables(db))
            optional = {
                "decision_settings",
                "ics_source", "ics_events",
                "usage_context",
                "pi_meter",
                "failure_details",
                "model_roles",
                "memory_candidates",
                "memory_summaries",
                "capability_checks",
                "rerank_profiles",
                "embedding_profiles",
                "pi_sessions",
                "pi_paths",
                "pi_budget",
                "memory_facts",
                "memory_removed",
                "memory_anchors",
                "turn_topics",
                "proactive_sent",
                "followup_state", "followup_sources",
                "proactive_review", "proactive_trial", "proactive_steps", "proactive_activity",
                "discovery_config",
                "discovery_state",
                "discovery_interests",
                "discovery_cards",
                "discovery_seen",
                "discovery_muted",
                "discovery_usage",
            }
            from core import goal_service
            optional |= goal_service.TABLES
            optional |= conversation.TABLES | progress.TABLES | {"knowledge_links"} | workflows.TABLES | experience.TABLES | execution.TABLES
            allowed -= optional
            if (
                (set(data) - optional)
                | {
                    "integrations",
                    "job_parts",
                    "activity_items",
                    "activity_links",
                    "design_tasks",
                    "design_trace",
                    "portrait_sets",
                    "image_usage",
                    "session_flags",
                    "feedback",
                    "suggestions",
                    "rhythm",
                    "decisions",
                    "model_profiles",
                    "attachments",
                    "message_attachments",
                    "response_feedback",
                    "message_meta",
                }
                != allowed
            ):
                raise ValueError("备份版本不兼容")
            db.execute("BEGIN")
            for name, rows in data.items():
                if name not in allowed and name not in optional:
                    continue
                if name == "discovery_cards":
                    for row in rows:
                        row.setdefault("ticket_date", "")
                        row.setdefault("reaction", "")
                        row.setdefault("reminded", 0)
                cols = [r[1] for r in db.execute(f'PRAGMA table_info("{name}")')]
                db.execute(f'DELETE FROM "{name}"')
                db.executemany(
                    f'INSERT INTO "{name}" VALUES(' + ",".join("?" * len(cols)) + ")",
                    ([r[c] for c in cols] for r in rows),
                )
            from memory.forget import replay
            replay(store, ledger)
            # 恢复到另一台设备后必须重新确认定时联网和模型选择。
            db.execute("UPDATE discovery_config SET enabled=0")
            db.execute("UPDATE proactive_trial SET enabled=0")
            db.execute("UPDATE proactive_review SET queued=0")
            db.execute("DELETE FROM discovery_state WHERE key GLOB 'news_watch_*'")
            db.execute("DELETE FROM capability_checks")
            db.execute("DELETE FROM model_roles WHERE role IN ('compress','router','rerank','embed','extract','batch_extract','auto_save')")
            db.execute("DELETE FROM memory_candidates WHERE state IN ('排队','待总结','已处理','总结失败')")
            db.execute("UPDATE workflows SET state='暂停' WHERE state='等待'")
            workflows.recover(db)
            db.execute("DELETE FROM peers")
            db.execute(
                "UPDATE inbox SET status='已断开' WHERE status IN ('待处理','已拟稿')"
            )
            db.execute("UPDATE jobs SET status='中断' WHERE status='运行中'")
            db.commit()
            store.key()
            for name, content in doc["files"].items():
                path = Path(name)
                if (
                    len(path.parts) < 2
                    or path.parts[0] not in ("memory", "workspace", "attachments")
                    or ".." in path.parts
                ):
                    raise ValueError("非法路径")
                dest = root / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(base64.b64decode(content, validate=True))
                dest.chmod(0o600)
            store.audit(None, "恢复备份", "请重新配对渠道")
        finally:
            db.close()
        if target.exists():
            raise ValueError("目标目录已存在")
        root.rename(target)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["audit", "export", "import", "migrate", "reindex"])
    parser.add_argument("--file", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--include-keys", action="store_true")
    a = parser.parse_args()
    if a.action == "audit":
        issues = inspect(ROOT)
        print("\n".join(issues) or "未发现已知风险")
        return int(bool(issues))
    if a.action == "import":
        if not a.file or not a.target:
            parser.error("需要 --file 和 --target")
        ledger = []
        source = ROOT / "linger.sqlite"
        if source.is_file() and not source.is_symlink():
            db = sqlite3.connect(source.absolute().as_uri() + "?mode=ro", uri=True)
            try:
                if "memory_removed" in tables(db):
                    ledger = db.execute("SELECT digest,mid,sid FROM memory_removed").fetchall()
            finally:
                db.close()
        restore(a.file.read_bytes(), getpass.getpass("备份口令 "), a.target, ledger=ledger)
        print("已恢复，请检查计划任务并重新配对渠道")
        return 0
    if a.action == "migrate" and (ROOT / "linger.sqlite").exists():
        path = ROOT / "before-stage5.sqlite"
        if path.exists() or path.is_symlink() or (ROOT / "linger.sqlite").is_symlink():
            raise ValueError("备份已存在或路径不安全")
        src = sqlite3.connect(ROOT / "linger.sqlite")
        dest = sqlite3.connect(path)
        src.backup(dest)
        src.close()
        dest.close()
    if a.action in ("export", "reindex") and not (ROOT / "linger.sqlite").is_file():
        raise ValueError()
    store = Store(ROOT)
    if a.action == "reindex":
        from memory import index
        index.reset(store)
        index.sync(store)
    if a.action == "migrate":
        Jobs(store)
    if a.action == "export":
        if "jobs" not in tables(store.db):
            raise ValueError()
        if not a.file:
            parser.error("需要 --file")
        password = getpass.getpass("备份口令 ")
        if password != getpass.getpass("再次输入 "):
            raise ValueError()
        payload = export(store, password, a.include_keys)
        with a.file.open("xb") as f:
            f.write(payload)
    store.db.close()
    print("操作完成")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        raise SystemExit("操作失败，请检查目录、口令、文件完整性和版本") from None
