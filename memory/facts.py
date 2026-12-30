"""显式事实版本管理。记录来源摘要，不将原文再次持久化。"""

from datetime import date
from fastapi import HTTPException
from pydantic import BaseModel, Field
from memory import index

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_facts(
 id INTEGER PRIMARY KEY AUTOINCREMENT,subject TEXT,attribute TEXT,scope TEXT,
 start TEXT,source TEXT,importance INTEGER,UNIQUE(subject,attribute,scope,start));
CREATE INDEX IF NOT EXISTS fact_source ON memory_facts(source);
CREATE TRIGGER IF NOT EXISTS memory_exclusion AFTER INSERT ON excluded BEGIN
 UPDATE memory_facts SET source=NULL WHERE source=new.digest;
END;
"""


class Fact(BaseModel):
    subject: str = Field(min_length=1, max_length=60)
    attribute: str = Field(min_length=1, max_length=60)
    scope: str = Field(min_length=1, max_length=60)
    start: date
    source: str = Field(pattern="^[a-f0-9]{64}$")
    importance: int = Field(default=3, ge=1, le=5)
    previous: int = Field(default=0, ge=0)
    candidate: int = Field(default=0, ge=0)


def current(store, when):
    return store.rows(
        """SELECT * FROM memory_facts f WHERE start<=? AND NOT EXISTS(
        SELECT 1 FROM memory_facts n WHERE n.scope=f.scope AND n.subject=f.subject AND n.attribute=f.attribute AND n.start<=? AND n.start>f.start)
        ORDER BY importance DESC,start DESC,id DESC""",
        when,
        when,
    )


def routes(app, store):
    @app.get("/api/facts")
    async def facts(when: date | None = None):
        await index.drain(store)
        result = []
        for row in current(store, (when or date.today()).isoformat()):
            if row["source"]:
                try:
                    row.update(index.evidence(store, [row["source"]])[0])
                except ValueError:
                    row["内容"] = "来源已变化，等待重新核对"
                result.append(row)
        return result

    @app.post("/api/facts")
    async def confirm(f: Fact):
        fields = (f.subject.strip(), f.attribute.strip(), f.scope.strip())
        if not all(fields) or any(store.clean(t) != t for t in fields):
            raise HTTPException(400, "请填写不含敏感信息的字段")
        await index.drain(store)
        try:
            index.evidence(store, [f.source])
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        if f.candidate:
            from memory import candidates

            row = store.db.execute(
                "SELECT * FROM memory_candidates WHERE mid=? AND source=? AND state='候选'",
                (f.candidate, f.source),
            ).fetchone()
            if not row or not candidates.valid(store, row):
                raise HTTPException(409, "候选已失效")
        latest = store.db.execute(
            "SELECT * FROM memory_facts WHERE subject=? AND attribute=? AND scope=? ORDER BY start DESC LIMIT 1",
            fields,
        ).fetchone()
        if (latest["id"] if latest and latest["source"] else 0) != f.previous:
            raise HTTPException(409, "已有同范围记录，请重新核对后确认替代")
        if latest and latest["start"] > f.start.isoformat():
            raise HTTPException(409, "生效时间早于最近版本")
        with store.db:
            store.db.execute("BEGIN IMMEDIATE")
            store.db.execute(
                "INSERT OR REPLACE INTO memory_facts(subject,attribute,scope,start,source,importance) VALUES(?,?,?,?,?,?)",
                (*fields, f.start.isoformat(), f.source, f.importance),
            )
            if f.candidate:
                store.db.execute(
                    "UPDATE memory_candidates SET state='已确认',proposal='' WHERE mid=?",
                    (f.candidate,),
                )
            store.audit(None, "登记事实", "已确认")
        return True

    @app.post("/api/facts/{ident}/remove")
    async def remove(ident: int):
        store.db.execute(
            "DELETE FROM memory_facts WHERE (subject,attribute,scope) IN (SELECT subject,attribute,scope FROM memory_facts WHERE id=?)",
            (ident,),
        )
        store.audit(None, "移除事实版本链", "保留原文")
        return True


def relevant(store, question):
    """仅在用户明确提到适用范围和主体或属性时装配已确认版本。"""
    import re
    from datetime import timedelta

    when = date.today()
    explicit = re.search(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", question)
    try:
        if explicit:
            when = date.fromisoformat(explicit[1])
        elif "上月" in question or "上个月" in question:
            when = when.replace(day=1) - timedelta(days=1)
    except ValueError:
        return []
    result = []
    for row in current(store, when.isoformat()):
        if not row["source"] or (
            row["scope"] != "全局" and row["scope"] not in question
        ):
            continue
        if row["subject"] not in question and (
            row["scope"] == "全局" or row["attribute"] not in question
        ):
            continue
        try:
            data = index.evidence(store, [row["source"]])[0]
        except ValueError:
            continue
        result.append(
            {
                "范围": row["scope"],
                "主体": row["subject"],
                "属性": row["attribute"],
                "生效": row["start"],
                **data,
            }
        )
        if len(result) >= 4:
            break
    return result


def context(store, question, *, cloud=False):
    from memory import summaries

    return relevant(store, question) + summaries.relevant(store, question, cloud=cloud)


def conflicts(store, text):
    """只报告具名范围内有明确取值的矛盾，不自动覆盖。"""
    import re

    if not store.db.execute("SELECT 1 FROM memory_facts LIMIT 1").fetchone():
        return []
    matches = []
    for item in relevant(store, text):
        if (
            item["主体"] not in text
            or item["属性"] not in text
            or re.search(r"[?？“”「」]|吗|假设|如果|例如|比如|转述", text)
        ):
            continue
        pattern = (
            re.escape(item["主体"])
            + r"(?:的|目前|现在)?"
            + re.escape(item["属性"])
            + r"\s*(?:从.+?改成|改成|改用|变更为|使用|是|为|[:：=])\s*([\w.-]{2,50})"
        )
        assignment = re.search(pattern, text)
        if assignment and assignment[1].lower() not in item["内容"].lower():
            matches.append(
                dict(
                    范围=item["范围"],
                    主体=item["主体"],
                    属性=item["属性"],
                    来源=item["来源"],
                    旧值=item["内容"],
                )
            )
    return matches
