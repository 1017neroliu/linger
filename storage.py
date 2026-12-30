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
from core import capabilities, model_roles, experience, execution, conversation, continuity as progress
from memory import candidates, graph, service_profiles, embeddings
from memory import context, facts, forget, index, semantic


CONTEXT_LIMIT = 10000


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
        self.session_roots = {}
        self.pending_decisions = set()  # 仅供诊断核对，不能用于批准操作
        self.file_context = {}
        self.root = Path(root).absolute()
        self.workspace = self.root / "workspace"
        self.memory = self.root / "memory"
        self.attachment_dir = self.root / "attachments"
        for path in (self.root, self.workspace, self.memory, self.attachment_dir):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.is_symlink():
                raise ValueError("数据目录不能是软链接")
        if any((self.root / n).is_symlink() for n in ("vault.key", "linger.sqlite")):
            raise ValueError("数据文件不能是软链接")
        self.db = sqlite3.connect(self.root / "linger.sqlite", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        from core.migrations import upgrade
        upgrade(self.db)
        budget.init(self.db)
        self.db.executescript(skills.SCHEMA)
        self.db.executescript(
            """

CREATE TABLE IF NOT EXISTS session_flags(sid INTEGER PRIMARY KEY,pinned INTEGER DEFAULT 0,archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS suggestions(source TEXT PRIMARY KEY,topic TEXT,title TEXT,value TEXT,minutes INTEGER,stamp REAL);
CREATE TABLE IF NOT EXISTS feedback(source TEXT PRIMARY KEY,topic TEXT,choice TEXT,until REAL);
CREATE TABLE IF NOT EXISTS rhythm(id INTEGER PRIMARY KEY,start INTEGER,end INTEGER,cap INTEGER,day TEXT,count INTEGER,last REAL);
INSERT OR IGNORE INTO rhythm VALUES(1,22,7,3,'',0,0);

        CREATE TABLE IF NOT EXISTS portrait_sets(id TEXT PRIMARY KEY,frames TEXT,icon TEXT,profile TEXT,reference TEXT);
        CREATE TABLE IF NOT EXISTS image_usage(id INTEGER PRIMARY KEY,day TEXT,task TEXT,model TEXT,neurons REAL);
        CREATE TABLE IF NOT EXISTS design_trace(id INTEGER PRIMARY KEY,task TEXT,ms INTEGER,phase TEXT,chars INTEGER,code TEXT);
        CREATE INDEX IF NOT EXISTS design_trace_task ON design_trace(task);
        CREATE TABLE IF NOT EXISTS design_tasks(id TEXT PRIMARY KEY,description TEXT,base TEXT,reference INTEGER,started REAL,stage TEXT,status TEXT,result TEXT,detail TEXT,ended REAL);
        CREATE TABLE IF NOT EXISTS activity_links(item INTEGER PRIMARY KEY,design TEXT,job INTEGER,runs INTEGER);
        CREATE TABLE IF NOT EXISTS activity_items(id INTEGER PRIMARY KEY,sid INTEGER,draft INTEGER,kind TEXT,title TEXT,content TEXT,stamp TEXT,seen INTEGER DEFAULT 0,later REAL DEFAULT 0,announced INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS decisions(mid INTEGER PRIMARY KEY,card TEXT);
        CREATE TABLE IF NOT EXISTS relations(id INTEGER PRIMARY KEY,person TEXT,link TEXT,other TEXT,UNIQUE(person,link,other));
        CREATE TABLE IF NOT EXISTS message_time(id INTEGER PRIMARY KEY,created TEXT);
        CREATE TABLE IF NOT EXISTS servers(endpoint TEXT PRIMARY KEY,schema TEXT,ok INTEGER);
        CREATE TABLE IF NOT EXISTS excluded(digest TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY,title TEXT);
        CREATE TABLE IF NOT EXISTS pi_paths(sid INTEGER PRIMARY KEY,path TEXT NOT NULL,single INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS pi_sessions(sid INTEGER PRIMARY KEY,project TEXT NOT NULL,session TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,sid INTEGER,role TEXT,content TEXT);
        CREATE INDEX IF NOT EXISTS history ON messages(sid,id);
        -- 旧版本把调用前的过渡语当成断点。只投影显示角色，保留原始消息和审计。
        CREATE TEMP VIEW chat_history AS
        SELECT m.id,m.sid,m.content,CASE WHEN m.role='partial' AND EXISTS (
            SELECT 1 FROM messages e WHERE e.sid=m.sid AND e.id>m.id AND e.role='error'
            AND (e.content LIKE '未知记忆文件。已保留%' OR e.content LIKE '已拒绝或确认超时，未执行。已保留%'
                 OR e.content LIKE '已拦截命令%已保留%')
            AND NOT EXISTS (SELECT 1 FROM messages n WHERE n.sid=m.sid AND n.id>m.id AND n.id<e.id
                            AND n.role IN ('user','assistant','partial','error'))
        ) THEN 'tool' ELSE m.role END AS role FROM messages m;
        CREATE TEMP VIEW checkpoints AS
        SELECT m.* FROM chat_history m WHERE m.role='partial' AND NOT EXISTS (
            SELECT 1 FROM messages n WHERE n.sid=m.sid AND n.id>m.id AND n.role IN ('user','partial','assistant'));
        CREATE TABLE IF NOT EXISTS failure_details(mid INTEGER PRIMARY KEY,detail TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,time TEXT,sid INTEGER,action TEXT,result TEXT);
        CREATE INDEX IF NOT EXISTS audit_action ON audit(action);
        CREATE TABLE IF NOT EXISTS task_checkpoints(
            id INTEGER PRIMARY KEY AUTOINCREMENT,sid INTEGER,trace TEXT,task TEXT,
            step INTEGER,state TEXT,result TEXT,created TEXT
        );
        CREATE INDEX IF NOT EXISTS task_checkpoint_trace ON task_checkpoints(trace,step);
        CREATE TABLE IF NOT EXISTS task_recovery(
            trace TEXT PRIMARY KEY, sid INTEGER NOT NULL, mid INTEGER NOT NULL,
            scope TEXT UNIQUE NOT NULL, state TEXT NOT NULL, due REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, payload BLOB, delivery INTEGER
        );
        CREATE INDEX IF NOT EXISTS recovery_due ON task_recovery(state,due);
        CREATE TABLE IF NOT EXISTS config(provider TEXT PRIMARY KEY,model TEXT,secret TEXT);
        INSERT OR IGNORE INTO config(provider,model,secret) VALUES('openai','gpt-4o-mini',''),('ollama','qwen3:8b','');
        CREATE TABLE IF NOT EXISTS model_profiles(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('openai','ollama')),model TEXT NOT NULL,base_url TEXT NOT NULL DEFAULT 'https://api.openai.com/v1',secret TEXT DEFAULT '',created TEXT);
        CREATE TABLE IF NOT EXISTS attachments(id INTEGER PRIMARY KEY AUTOINCREMENT,sid INTEGER DEFAULT 0,name TEXT,mime TEXT,size INTEGER,kind TEXT,text TEXT,stored TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS message_attachments(mid INTEGER,aid INTEGER,PRIMARY KEY(mid,aid));
        CREATE TABLE IF NOT EXISTS message_meta(mid INTEGER PRIMARY KEY,provider TEXT,label TEXT,model TEXT);
        CREATE TABLE IF NOT EXISTS response_feedback(mid INTEGER PRIMARY KEY,sid INTEGER,rating INTEGER CHECK(rating IN (1,-1)),reason TEXT DEFAULT '',created TEXT);
        """
        )
        if "base_url" not in {
            row[1] for row in self.db.execute("PRAGMA table_info(config)")
        }:
            self.db.execute(
                "ALTER TABLE config ADD COLUMN base_url TEXT NOT NULL DEFAULT 'https://api.openai.com/v1'"
            )
        self.db.executescript(service_profiles.SCHEMA)
        key = self.root / "vault.key"
        if not key.exists():
            if self.db.execute(
                "SELECT 1 FROM config WHERE secret!='' UNION ALL SELECT 1 FROM integrations "
                "UNION ALL SELECT 1 FROM embedding_profiles WHERE secret!='' "
                "UNION ALL SELECT 1 FROM rerank_profiles WHERE secret!='' "
                "UNION ALL SELECT 1 FROM model_profiles WHERE secret!=''"
            ).fetchone():
                raise ValueError("请恢复原 vault.key")
            atomic(key, Fernet.generate_key().decode())
        self.cipher = Fernet(key.read_bytes())
        self.secret = self.key()
        self.rerank_status = ""
        self._profile_secrets = []
        self.reload_profile_secrets()
        self.image_key = self.root / "workers.enc"
        if self.image_key.is_symlink():
            raise ValueError("无效生图配置")
        self.image_account = self.image_token = ""
        self.image_model = "klein"
        if self.image_key.exists():
            # 兼容原先只保存账户和密钥的两行配置。
            saved = (
                self.cipher.decrypt(self.image_key.read_bytes()).decode().split("\n")
            )
            self.image_account, self.image_token = saved[:2]
            if len(saved) == 3 and saved[2] in ("klein", "schnell"):
                self.image_model = saved[2]
        self.muse_key = self.root / "muse.enc"
        self.provider_file = self.root / "image-provider"
        if self.muse_key.is_symlink() or self.provider_file.is_symlink():
            raise ValueError("无效生图配置")
        self.muse_token = (
            self.cipher.decrypt(self.muse_key.read_bytes()).decode()
            if self.muse_key.exists()
            else ""
        )
        self.image_service = (
            self.provider_file.read_text()
            if self.provider_file.exists()
            else "cloudflare"
        )
        if self.image_service not in ("cloudflare", "muse"):
            raise ValueError("未知生图服务")
        self.notes()
        index.init(self.db)
        from core import decision_events
        self.db.executescript(decision_events.TRIGGERS)
        self.db.executescript(context.SCHEMA + semantic.SCHEMA + facts.SCHEMA + forget.SCHEMA)
        self.db.executescript(experience.SCHEMA + execution.SCHEMA + progress.SCHEMA + graph.SCHEMA + conversation.SCHEMA)
        from memory import summaries
        self.db.executescript(summaries.SCHEMA)
        self.db.executescript(candidates.SCHEMA + model_roles.SCHEMA + embeddings.SCHEMA + capabilities.SCHEMA)
        from core import self_help
        self.db.executescript(self_help.SCHEMA)
        self.embedding_error = ""
        self.embedding_block = ""
        self.vector_generation = 0
        embeddings.restore_pause(self)
        self.rerank_warning = ""
        self.encoder = None
        self.embedding_status = "本机关键词检索 · 未启用语义模型"

    @property
    def image_configured(self) -> bool:
        return bool(
            self.muse_token if self.image_service == "muse" else self.image_token
        )

    def rows(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args)]

    def key(self):
        value = self.db.execute(
            "SELECT secret FROM config WHERE provider='openai'"
        ).fetchone()[0]
        return self.cipher.decrypt(value.encode()).decode() if value else ""

    def reload_profile_secrets(self):
        values = []
        for row in self.db.execute("SELECT secret FROM model_profiles UNION ALL SELECT secret FROM rerank_profiles UNION ALL SELECT secret FROM embedding_profiles"):
            if row["secret"]:
                try:
                    values.append(self.cipher.decrypt(row["secret"].encode()).decode())
                except Exception:
                    raise ValueError("模型配置密钥异常，请恢复主密钥或重新配置")
        self._profile_secrets = values

    def secret_values(self):
        return [
            value
            for value in (
                self.secret,
                getattr(self, "image_token", ""),
                getattr(self, "muse_token", ""),
                getattr(self, "discovery_token", ""),
                *self._profile_secrets,
            )
            if value
        ]

    def clean(self, text):
        if getattr(self, "discovery_token", ""):
            text = text.replace(self.discovery_token, "[密钥]")
        if self.muse_token:
            text = text.replace(self.muse_token, "[密钥]")
        if self.image_token:
            text = text.replace(self.image_token, "[密钥]")
        if self.secret:
            text = text.replace(self.secret, "[密钥]")
        for value in self._profile_secrets:
            text = text.replace(value, "[密钥]")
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

    def provider_kind(self, provider):
        if provider == "offline":
            return "offline"
        if provider in ("openai", "ollama"):
            return provider
        if isinstance(provider, str) and provider.startswith("profile:"):
            try:
                ident = int(provider.split(":", 1)[1])
            except ValueError:
                return None
            row = self.db.execute(
                "SELECT kind FROM model_profiles WHERE id=?", (ident,)
            ).fetchone()
            return row["kind"] if row else None
        return None

    def provider_label(self, provider):
        kind = self.provider_kind(provider)
        if kind is None:
            return "模型"
        if kind == "offline":
            return "离线指令"
        if provider in ("openai", "ollama"):
            return "OpenAI" if kind == "openai" else "Ollama"
        row = self.db.execute(
            "SELECT name FROM model_profiles WHERE id=?",
            (int(provider.split(":", 1)[1]),),
        ).fetchone()
        return row["name"] if row else "模型"

    def model_config(self, provider):
        kind = self.provider_kind(provider)
        if kind is None or kind == "offline":
            raise ValueError("模型配置不存在，请重新选择")
        if provider in ("openai", "ollama"):
            row = self.db.execute(
                "SELECT model,base_url FROM config WHERE provider=?", (provider,)
            ).fetchone()
            if not row:
                raise ValueError("模型配置不存在，请重新选择")
            return dict(
                kind=kind,
                model=row["model"],
                base_url=row["base_url"] if kind == "openai" else "",
                secret=self.secret if kind == "openai" else "",
                name=self.provider_label(provider),
            )
        row = self.db.execute(
            "SELECT name,kind,model,base_url,secret FROM model_profiles WHERE id=?",
            (int(provider.split(":", 1)[1]),),
        ).fetchone()
        if not row:
            raise ValueError("模型配置不存在，请重新选择")
        secret = (
            self.cipher.decrypt(row["secret"].encode()).decode()
            if row["secret"]
            else ""
        )
        return dict(
            kind=row["kind"],
            model=row["model"],
            base_url=row["base_url"] if row["kind"] == "openai" else "",
            secret=secret if row["kind"] == "openai" else "",
            name=row["name"],
        )

    def provider_source(self, provider):
        kind = self.provider_kind(provider)
        if kind is None:
            return ""
        if kind == "offline":
            return "离线回答"
        try:
            config = self.model_config(provider)
        except ValueError:
            return ""
        return f"{config['name']} · {config['model']}"

    def set_message_source(self, mid, provider):
        if not mid or self.provider_kind(provider) is None:
            return
        label = self.provider_source(provider)
        if not label:
            return
        model = "" if self.provider_kind(provider) == "offline" else self.model_config(provider)["model"]
        self.db.execute(
            "INSERT OR REPLACE INTO message_meta(mid,provider,label,model) VALUES(?,?,?,?)",
            (mid, self.clean(provider), self.clean(label), self.clean(model)),
        )

    def profiles(self):
        result = []
        for row in self.db.execute("SELECT * FROM model_profiles ORDER BY id"):
            secret = (
                self.cipher.decrypt(row["secret"].encode()).decode()
                if row["secret"]
                else ""
            )
            item = dict(
                id=row["id"],
                name=row["name"],
                kind=row["kind"],
                model=row["model"],
                base_url=row["base_url"] if row["kind"] == "openai" else "",
                has_key=bool(secret),
            )
            if secret:
                item["fingerprint"] = hashlib.sha256(
                    secret.encode()
                ).hexdigest()[:10]
            result.append(item)
        return result

    def configure_profile(
        self, name, kind, model, key, base_url=None, ident=None
    ):
        base = (
            (base_url or "https://api.openai.com/v1")
            if kind == "openai"
            else "https://api.openai.com/v1"
        )
        existing = (
            self.db.execute(
                "SELECT secret FROM model_profiles WHERE id=?", (ident,)
            ).fetchone()
            if ident
            else None
        )
        if key is not None:
            enc = self.cipher.encrypt(key.encode()).decode() if key else ""
        else:
            enc = existing["secret"] if existing and kind == "openai" else ""
            if existing and existing["secret"] and kind == "ollama":
                enc = ""
        if ident:
            self.db.execute(
                "UPDATE model_profiles SET name=?,kind=?,model=?,base_url=?,secret=? WHERE id=?",
                (name, kind, model, base, enc, ident),
            )
        else:
            ident = self.db.execute(
                "INSERT INTO model_profiles(name,kind,model,base_url,secret,created) VALUES(?,?,?,?,?,?)",
                (name, kind, model, base, enc, now()),
            ).lastrowid
        self.reload_profile_secrets()
        self.audit(None, name, "更新模型配置" if existing else "添加模型配置")
        return ident

    def delete_profile(self, ident):
        row = self.db.execute(
            "SELECT name FROM model_profiles WHERE id=?", (ident,)
        ).fetchone()
        if not row:
            raise ValueError("模型配置不存在，请重新选择")
        self.db.execute("DELETE FROM model_profiles WHERE id=?", (ident,))
        self.reload_profile_secrets()
        self.audit(None, row["name"], "删除模型配置")

    def target(self, provider):
        if isinstance(provider, str) and provider.startswith("profile:"):
            kind = self.provider_kind(provider)
            if kind is None:
                return ""
            row = self.db.execute(
                "SELECT name,kind,model,base_url,secret FROM model_profiles WHERE id=?",
                (int(provider.split(":", 1)[1]),),
            ).fetchone()
            secret = (
                self.cipher.decrypt(row["secret"].encode()).decode()
                if row["secret"]
                else ""
            )
            fingerprint = hashlib.sha256(secret.encode()).hexdigest()[:10] if secret else ""
            return str(
                dict(
                    provider=provider,
                    kind=row["kind"],
                    model=row["model"],
                    base_url=row["base_url"] if row["kind"] == "openai" else "",
                    fingerprint=fingerprint,
                )
            )
        return str(
            next((s for s in self.settings() if s["provider"] == provider), {})
        )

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
            if path.is_symlink() or (
                path.exists() and (not path.is_file() or path.stat().st_nlink != 1)
            ):
                raise ValueError("记忆文件不能是链接或特殊文件")
            if not path.exists():
                atomic(path, "")
            result[name] = self.clean(path.read_text(encoding="utf8"))
        return result

    def audit(self, sid, action, result):
        self.db.execute(
            "INSERT INTO audit(time,sid,action,result) VALUES(?,?,?,?)",
            (now(), sid, self.clean(action), result),
        )

    def notify(self, sid, kind, title, content, draft=None):
        return self.db.execute(
            "INSERT INTO activity_items(sid,draft,kind,title,content,stamp) VALUES(?,?,?,?,?,?)",
            (sid, draft, kind, self.clean(title)[:100], self.clean(content), now()),
        ).lastrowid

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
        from memory.forget import exclude_source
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
                exclude_source(self, digest, sid=row["sid"], mid=row["id"])

    def attachments_for(self, mid):
        return self.rows(
            "SELECT a.id,a.name,a.mime,a.size,a.kind FROM message_attachments m JOIN attachments a ON a.id=m.aid WHERE m.mid=? ORDER BY a.id",
            mid,
        )

    def attachment_notes(self, mid, limit=8):
        parts = []
        for row in self.rows(
            "SELECT a.* FROM message_attachments m JOIN attachments a ON a.id=m.aid WHERE m.mid=? ORDER BY a.id",
            mid,
        ):
            kind = row["kind"]
            if kind == "image":
                parts.append(f"[图片附件：{row['name']}]")
            elif kind == "video":
                parts.append(
                    f"[视频附件：{row['name']}（{row['size']} 字节，无法直接观看）]"
                )
            elif kind == "text":
                body = (row["text"] or "")[:3000]
                note = "（仅前 3000 字）" if len(row["text"] or "")>3000 else ""
                parts.append(f"[附件：{row['name']}{note}]\n{body}")
            else:
                parts.append(
                    f"[附件：{row['name']} · {row['mime'] or '未知类型'} · {row['size']} 字节]"
                )
            if len(parts) >= limit:
                break
        return parts

    def vision_messages(self, messages, mid):
        # 仅最新一条带图片附件的用户消息转为 OpenAI 多模态内容。
        rows = self.rows(
            """SELECT a.id,a.mime,a.stored FROM message_attachments m
            JOIN attachments a ON a.id=m.aid WHERE m.mid=? AND a.kind='image' ORDER BY a.id""",
            mid or 0,
        )
        if not rows:
            return messages
        result = [dict(m) for m in messages]
        for message in reversed(result):
            if message["role"] != "user":
                continue
            content = [dict(type="text", text=message["content"])]
            for row in rows[:4]:
                path = self.attachment_path(row["stored"])
                if not path.is_file() or path.stat().st_size > 5 * 1024 * 1024:
                    continue
                import base64

                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                content.append(
                    dict(
                        type="image_url",
                        image_url=dict(url=f"data:{row['mime']};base64,{encoded}"),
                    )
                )
            message["content"] = content
            break
        return result

    def attachment_path(self, stored):
        return self.attachment_dir / stored

    def context(self, sid):
        return context.build(self, sid, CONTEXT_LIMIT)

    def feedback_rows(self, limit=8):
        return self.rows(
            """SELECT f.mid,f.rating,f.reason,m.content FROM response_feedback f
            JOIN messages m ON m.id=f.mid WHERE NOT EXISTS(SELECT 1 FROM pi_sessions p WHERE p.sid=m.sid) ORDER BY f.mid DESC LIMIT ?""",
            limit,
        )

    def save_user_feedback(self, mid, sid, rating, reason, answer):
        path = self.memory / "USER.md"
        if path.is_symlink():
            raise ValueError("记忆文件不能是软链接")
        body = path.read_text(encoding="utf8") if path.exists() else ""
        lines = [
            line
            for line in body.splitlines()
            if not line.startswith(f"[反馈 #{mid}]")
        ]
        if rating and not self.rows("SELECT 1 FROM pi_sessions WHERE sid=?", sid):
            excerpt = " ".join((reason or answer or "").split())[:120]
            lines.append(
                f"[反馈 #{mid}] {'满意' if rating == 1 else '不满意'}：{excerpt}"
            )
            kept = [line for line in lines if line.startswith("[反馈 #")]
            if len(kept) > 20:
                drop = set(kept[: len(kept) - 20])
                lines = [
                    line
                    for line in lines
                    if line not in drop or not line.startswith("[反馈 #")
                ]
        text = "\n".join(lines) + ("\n" if lines else "")
        if text != body:
            atomic(path, text)

    def context_info(self, sid):
        summary, recent = self.context(sid)
        total = context.total(self, sid)
        return dict(
            used=len(summary) + sum(len(m["content"]) for m in recent),
            total=total,
            limit=CONTEXT_LIMIT,
            summary=re.sub(r"(?m)^#\d+ ", "", summary)[:460],
        )
