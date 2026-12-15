import hashlib
import os
import re
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet

import budget
import skills


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def atomic(path, text):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf8"
    ) as f:
        f.write(text)
    os.replace(f.name, path)


class Store:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.workspace = self.root / "workspace"
        self.memory = self.root / "memory"
        for path in (self.root, self.workspace, self.memory):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.is_symlink():
                raise ValueError("数据目录不能是软链接")
        if any((self.root / n).is_symlink() for n in ("vault.key", "linger.sqlite")):
            raise ValueError("数据文件不能是软链接")
        self.db = sqlite3.connect(self.root / "linger.sqlite", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        budget.init(self.db)
        self.db.executescript(skills.SCHEMA)
        self.db.executescript(
            """
        CREATE TABLE IF NOT EXISTS relations(id INTEGER PRIMARY KEY,person TEXT,link TEXT,other TEXT,UNIQUE(person,link,other));
        CREATE TABLE IF NOT EXISTS message_time(id INTEGER PRIMARY KEY,created TEXT);
        CREATE TABLE IF NOT EXISTS servers(endpoint TEXT PRIMARY KEY,schema TEXT,ok INTEGER);
        CREATE TABLE IF NOT EXISTS excluded(digest TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY,title TEXT);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,sid INTEGER,role TEXT,content TEXT);
        CREATE INDEX IF NOT EXISTS history ON messages(sid,id);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,time TEXT,sid INTEGER,action TEXT,result TEXT);
        CREATE TABLE IF NOT EXISTS config(provider TEXT PRIMARY KEY,model TEXT,secret TEXT);
        INSERT OR IGNORE INTO config(provider,model,secret) VALUES('openai','gpt-4o-mini',''),('ollama','qwen3:8b','');
        """
        )
        if "base_url" not in {
            row[1] for row in self.db.execute("PRAGMA table_info(config)")
        }:
            self.db.execute(
                "ALTER TABLE config ADD COLUMN base_url TEXT NOT NULL DEFAULT 'https://api.openai.com/v1'"
            )
        key = self.root / "vault.key"
        if not key.exists():
            if self.db.execute(
                "SELECT 1 FROM config WHERE secret!='' UNION ALL SELECT 1 FROM integrations"
            ).fetchone():
                raise ValueError("请恢复原 vault.key")
            atomic(key, Fernet.generate_key().decode())
        self.cipher = Fernet(key.read_bytes())
        self.secret = self.key()
        self.notes()

    def rows(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args)]

    def key(self):
        value = self.db.execute(
            "SELECT secret FROM config WHERE provider='openai'"
        ).fetchone()[0]
        return self.cipher.decrypt(value.encode()).decode() if value else ""

    def clean(self, text):
        if self.secret:
            text = text.replace(self.secret, "[密钥]")
        return re.sub(
            r"(?i)\bxoxb-[\w-]{10,}|\b\d{5,}:[\w-]{20,}|\bGOCSPX-[\w-]{8,}|\bya29\.[\w.-]{8,}|\bsk-[\w-]{8,}|\b\d{17}[\dx]\b|(?:api[_ -]?key|密码|密钥)\s*[:=：]\s*\S+",
            "[隐私]",
            text,
        )

    def settings(self):
        rows = self.rows("SELECT provider,model,base_url FROM config")
        for r in rows:
            if r["provider"] != "openai":
                r.pop("base_url")
            elif self.secret:
                r["fingerprint"] = hashlib.sha256(self.secret.encode()).hexdigest()[:10]
        return rows

    def configure(self, provider, model, key, base_url=None):
        if key is not None:
            enc = self.cipher.encrypt(key.encode()).decode() if key else ""
            self.db.execute(
                "UPDATE config SET model=?,secret=?,base_url=COALESCE(?,base_url) WHERE provider=?",
                (model, enc, base_url, provider),
            )
            self.secret = key
        else:
            self.db.execute(
                "UPDATE config SET model=?,base_url=COALESCE(?,base_url) WHERE provider=?",
                (model, base_url, provider),
            )
        self.audit(None, provider, "更新设置")

    def notes(self, archive=False):
        result = {}
        names = ["USER.md", "MEMORY.md", now()[:10] + ".md"]
        if archive:
            names.extend(
                sorted(
                    (
                        path.name
                        for path in self.memory.glob("*.md")
                        if path.name not in names
                        and re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", path.name)
                        and not path.is_symlink()
                        and path.is_file()
                    ),
                    reverse=True,
                )
            )
        for name in names:
            path = self.memory / name
            if path.is_symlink():
                raise ValueError("记忆文件不能是软链接")
            if not path.exists():
                atomic(path, "")
            result[name] = self.clean(path.read_text(encoding="utf8"))
        return result

    def audit(self, sid, action, result):
        self.db.execute(
            "INSERT INTO audit(time,sid,action,result) VALUES(?,?,?,?)",
            (now(), sid, self.clean(action), result),
        )

    def add(self, sid, role, text):
        ident = self.db.execute(
            "INSERT INTO messages(sid,role,content) VALUES(?,?,?)",
            (sid, role, self.clean(text)),
        )

        self.db.execute(
            "INSERT OR REPLACE INTO message_time VALUES(?,?)", (ident.lastrowid, now())
        )

        return ident.lastrowid

    def exclude_replaced(self, before, after):
        from recall import signature

        for line in set(before.splitlines()) - set(after.splitlines()):
            if not line.strip():
                continue
            for row in self.rows(
                "SELECT sid,id,content FROM messages WHERE role='user' AND instr(content,?)>0",
                line.strip(),
            ):
                digest = signature(
                    f"会话 {row['sid']} · 消息 {row['id']}", row["content"]
                )
                self.db.execute("INSERT OR IGNORE INTO excluded VALUES(?)", (digest,))

    def context(self, sid):
        rows = self.rows(
            "SELECT id,role,content FROM messages WHERE sid=? AND role IN ('user','assistant') ORDER BY id",
            sid,
        )
        recent = []
        size = 0
        while rows and (not recent or size + len(rows[-1]["content"]) <= 10000):
            row = rows.pop()
            size += len(row["content"])
            recent.insert(0, dict(role=row["role"], content=self.clean(row["content"])))
        # 保留原文，按优先级抽取有来源的句子，每次从历史重建。
        facts = []
        for row in rows:
            for line in re.split(r"[。！？\n]", row["content"]):
                if line.strip():
                    priority = bool(
                        re.search(
                            "决定|待办|约定|承诺|必须|记住|未完成|偏好|截止", line
                        )
                    )
                    facts.append((priority, f"#{row['id']} {line[:240]}"))
        summary = "\n".join(x[1] for x in sorted(facts, key=lambda x: not x[0]))[:3000]
        return self.clean(summary), recent
