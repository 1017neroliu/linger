"""按需投影来源记录。图中不复制历史消息，项目上下文始终按授权隔离。"""

import re
from datetime import date
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field
from memory import facts, index
from core.continuity import timeline

SCHEMA = """CREATE TABLE IF NOT EXISTS knowledge_links(id INTEGER PRIMARY KEY AUTOINCREMENT,subject TEXT,subject_kind TEXT,relation TEXT,object TEXT,object_kind TEXT,source TEXT,UNIQUE(subject,subject_kind,relation,object,object_kind,source));
CREATE INDEX IF NOT EXISTS link_source ON knowledge_links(source);
CREATE TRIGGER IF NOT EXISTS remove_link_source AFTER INSERT ON excluded BEGIN
 DELETE FROM knowledge_links WHERE source=new.digest;
END;"""
Kind = Literal["人物", "项目", "技术", "事件", "决定", "待办"]


class Link(BaseModel):
    subject: str = Field(min_length=1, max_length=60)
    subject_kind: Kind
    relation: str = Field(min_length=1, max_length=30)
    object: str = Field(min_length=1, max_length=60)
    object_kind: Kind
    source: str = Field(pattern="^[a-f0-9]{64}$")


def links(store):
    cache = {}
    for row in store.rows(
        """SELECT l.id lid,l.subject,l.subject_kind,l.relation,l.object,l.object_kind,d.* FROM knowledge_links l JOIN recall_docs d ON d.digest=l.source ORDER BY l.id DESC"""
    ):
        if row["mid"] and store.rows(
            """SELECT 1 FROM messages m WHERE id=? AND (EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=m.sid AND archived=1) OR EXISTS(SELECT 1 FROM peers p WHERE p.sid=m.sid))""",
            row["mid"],
        ):
            continue
        doc = index.resolve(store, row, cache)
        if doc:
            yield row, doc


def related(store, question):
    if not store.db.execute("SELECT 1 FROM knowledge_links LIMIT 1").fetchone():
        return []
    index.sync(store)
    result = []
    for row, doc in links(store):
        if not any(
            len(row[k]) >= 2 and row[k].casefold() in question.casefold()
            for k in ("subject", "object")
        ):
            continue
        result.append(
            dict(
                来源=doc["source"],
                生效="手动关联",
                内容=f"{row['subject']} · {row['relation']} · {row['object']}",
                依据=doc["text"][:220],
            )
        )
        if len(result) == 3:
            break
    return result


def build(store, project="", when=None):
    edges = []

    def add(a, left, relation, b, right, source, **extra):
        if left and right:
            edges.append(
                dict(
                    left=store.clean(left)[:140],
                    right=store.clean(right)[:140],
                    a=a,
                    b=b,
                    relation=store.clean(relation),
                    source=source,
                    **extra,
                )
            )

    if project:
        for item in timeline(store, project):
            source = f"项目会话 {item['sid']} · 消息 {item['mid']}"
            event = f"#{item['mid']} {item['goal'][:60]}"
            add("项目", item["name"], "任务", "事件", event, source, sid=item["sid"])
            for file in item["files"]:
                add("事件", event, "写回", "文件", file, source, sid=item["sid"])
            add(
                "事件", event, "确认", "决定", item["decision"], source, sid=item["sid"]
            )
            add(
                "事件",
                event,
                "下一步",
                "待办",
                item["next_step"],
                source,
                sid=item["sid"],
            )
        return edges
    index.sync(store)
    for row, doc in links(store):
        add(
            row["subject_kind"],
            row["subject"],
            row["relation"],
            row["object_kind"],
            row["object"],
            doc["source"],
            excerpt=doc["text"][:220],
            id=row["lid"],
        )
    for r in store.rows("SELECT * FROM relations ORDER BY id DESC"):
        add("人物", r["person"], r["link"], "人物", r["other"], f"关系登记 #{r['id']}")
    for r in facts.current(store, (when or date.today()).isoformat()):
        if not r["source"]:
            continue
        try:
            doc = index.evidence(store, [r["source"]])[0]
        except ValueError:
            continue
        add(
            "主体",
            r["subject"],
            r["attribute"],
            "事实",
            doc["内容"],
            f"{doc['来源']} · {r['start']} 起 · {r['scope']}",
        )
    for r in store.rows(
        """SELECT * FROM goals g WHERE done=0 AND NOT EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=g.sid AND f.archived=1) AND NOT EXISTS(SELECT 1 FROM pi_sessions p WHERE p.sid=g.sid)"""
    ):
        add(
            "目标",
            r["title"],
            "计划",
            "待办",
            r["plan"],
            f"目标 #{r['id']}",
            sid=r["sid"],
        )
    return edges


def suggest(text):
    """仅对清晰陈述生成候选，关系需要手动确认。"""
    if re.search(
        r"[?？]|不再|取消|并未|计划|可能|假设|比如|是否|没有|暂不|尚未|不使用", text
    ):
        return None
    for pattern, a, b in [
        (
            r"([\w-]{2,20}?)项目\s*(采用|使用|依赖)\s*([a-zA-Z][a-zA-Z0-9_.+-]{1,30})",
            "项目",
            "技术",
        ),
        (r"([\w-]{2,20}?)\s*(选用)\s*([a-zA-Z][a-zA-Z0-9_.+-]{1,30})", "项目", "技术"),
        (r"([\w-]{2,12}?)\s*(负责|参与|维护)\s*([\w-]{2,24}?)项目", "人物", "项目"),
        (r"([\w-]{2,20}?)项目\s*(决定|确定)\s*([^，。\n]{2,50})", "项目", "决定"),
    ]:
        match = re.search(pattern, text)
        if match:
            return dict(
                subject=match[1],
                subject_kind=a,
                relation=match[2],
                object=match[3],
                object_kind=b,
            )
    return None


def routes(app, store):
    @app.get("/api/knowledge/suggestions")
    async def suggestions():
        await index.drain(store)
        index.sync(store)
        rows = store.rows("""SELECT d.* FROM recall_docs d WHERE NOT EXISTS(SELECT 1 FROM knowledge_links l WHERE l.source=d.digest)
            AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.id=d.mid AND (EXISTS(SELECT 1 FROM peers p WHERE p.sid=m.sid) OR EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=m.sid AND f.archived=1))) ORDER BY d.id DESC LIMIT 100""")
        cache = {}
        result = []
        for row in rows:
            doc = index.resolve(store, row, cache)
            if not doc:
                continue
            proposal = suggest(doc["text"][:550])
            if proposal:
                result.append(
                    dict(
                        source=doc["source"],
                        text=doc["text"][:550],
                        digest=doc["digest"],
                        proposal=proposal,
                    )
                )
            if len(result) >= 6:
                break
        return result

    @app.get("/api/knowledge")
    async def graph(project: str = "", when: date | None = None):
        if not project:
            await index.drain(store)
        return build(store, project, when)

    @app.post("/api/knowledge")
    async def link(item: Link):
        fields = [
            item.subject.strip(),
            item.subject_kind,
            item.relation.strip(),
            item.object.strip(),
            item.object_kind,
            item.source,
        ]
        if not all(fields) or any(store.clean(x) != x for x in fields[:-1]):
            raise HTTPException(400, "请核对内容，移除敏感信息")
        await index.drain(store)
        try:
            index.evidence(store, [item.source])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not store.db.execute(
            "INSERT OR IGNORE INTO knowledge_links(subject,subject_kind,relation,object,object_kind,source) VALUES(?,?,?,?,?,?)",
            fields,
        ).rowcount:
            raise HTTPException(409, "该关联已经存在")
        store.audit(None, "知识关联", "确认创建")
        return True

    @app.post("/api/knowledge/{ident}/remove")
    async def remove(ident: int):
        if not store.db.execute(
            "DELETE FROM knowledge_links WHERE id=?", (ident,)
        ).rowcount:
            raise HTTPException(409, "关联已变化")
        store.audit(None, "知识关联", "删除关联，原文保留")
        return True
