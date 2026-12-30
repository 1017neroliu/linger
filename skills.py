"""本地 Markdown 技能。只提供方法参考，不能授予工具权限。"""

from fastapi import HTTPException
from pydantic import BaseModel, Field

SCHEMA = """
CREATE TABLE IF NOT EXISTS skills(name TEXT PRIMARY KEY,phrase TEXT UNIQUE,body TEXT,enabled INTEGER,revision INTEGER);
CREATE TABLE IF NOT EXISTS skill_metadata(name TEXT PRIMARY KEY,maintainer TEXT,verified_revision INTEGER);
CREATE TRIGGER IF NOT EXISTS remove_skill_metadata AFTER DELETE ON skills BEGIN
 DELETE FROM skill_metadata WHERE name=old.name;
END;
CREATE TABLE IF NOT EXISTS integrations(name TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS peers(channel TEXT,peer TEXT,room TEXT,sid INTEGER,PRIMARY KEY(channel,peer));
CREATE TABLE IF NOT EXISTS inbox(id INTEGER PRIMARY KEY,channel TEXT,event TEXT,peer TEXT,text TEXT,reply TEXT DEFAULT '',status TEXT DEFAULT '待处理',UNIQUE(channel,event));
CREATE TABLE IF NOT EXISTS cursors(channel TEXT PRIMARY KEY,position TEXT);
"""


class Skill(BaseModel):
    name: str = Field(pattern=r"^[\w-]{1,40}$")
    phrase: str = Field(min_length=2, max_length=60)
    body: str = Field(min_length=1, max_length=4000)
    maintainer: str = Field("本人", pattern=r"^[\w-]{1,40}$")
    enabled: bool = True
    revision: int = Field(0, ge=0)


def match(store, text):
    return store.db.execute(
        "SELECT * FROM skills WHERE enabled=1 AND instr(lower(?),lower(phrase))>0 ORDER BY length(phrase) DESC,name LIMIT 1",
        (text,),
    ).fetchone()


def save_skill(store, s: Skill, *, tested=False):
    with store.db:
        store.db.execute("BEGIN IMMEDIATE")
        _save(store, s)
        store.db.execute(
            """INSERT INTO skill_metadata VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET
        maintainer=excluded.maintainer,verified_revision=coalesce(excluded.verified_revision,skill_metadata.verified_revision)""",
            (s.name, s.maintainer, s.revision + 1 if tested else None),
        )
    return True


def _save(store, s: Skill):
    phrase = s.phrase.strip()
    body = s.body.strip()
    if (
        not body
        or len(phrase) < 2
        or any(store.clean(x) != x for x in (s.name, phrase, body, s.maintainer))
    ):
        raise HTTPException(400, "请补全内容并移除敏感信息")
    if store.rows(
        "SELECT name FROM skills WHERE lower(phrase)=lower(?) AND name!=?",
        phrase,
        s.name,
    ):
        raise HTTPException(409, "触发词已被使用")
    if s.revision:
        changed = store.db.execute(
            "UPDATE skills SET phrase=?,body=?,enabled=?,revision=revision+1 WHERE name=? AND revision=?",
            (phrase, body, s.enabled, s.name, s.revision),
        )
    else:
        changed = store.db.execute(
            "INSERT OR IGNORE INTO skills VALUES(?,?,?,?,1)",
            (s.name, phrase, body, s.enabled),
        )
    if not changed.rowcount:
        raise HTTPException(409, "同名技能已存在或版本已更新，请刷新")
    store.audit(None, "技能 " + s.name, "已保存并启用" if s.enabled else "已保存并停用")
    return True


class Verification(BaseModel):
    name: str = Field(pattern=r"^[\w-]{1,40}$")
    revision: int = Field(ge=1)


def routes(app, store):
    @app.post("/api/skills/verify")
    async def verify(req: Verification):
        if not store.db.execute(
            """INSERT INTO skill_metadata SELECT name,'本人',revision FROM skills WHERE name=? AND revision=?
        ON CONFLICT(name) DO UPDATE SET verified_revision=excluded.verified_revision""",
            (req.name, req.revision),
        ).rowcount:
            raise HTTPException(409, "技能版本已更新，请刷新后复核")
        store.audit(None, "技能 " + req.name, "本人已验证 v" + str(req.revision))
        return True

    @app.post("/api/skills")
    async def save(s: Skill):
        return save_skill(store, s)
