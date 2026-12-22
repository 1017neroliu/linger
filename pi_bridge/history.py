"""只共享同项目、未归档对话的实际写入回执，不传递原聊天和源码。"""

import hashlib
from fastapi import HTTPException
from . import workspace


def recent(store, project):
    if project not in workspace.projects(store.root):
        raise ValueError("项目未授权")
    rows = store.rows(
        """SELECT m.id,m.sid,m.content,t.created FROM pi_sessions p JOIN messages m ON m.sid=p.sid
        JOIN message_time t ON t.id=m.id WHERE p.project=? AND m.role='tool' AND m.content LIKE 'Pi · 已写入 %'
        AND NOT EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=p.sid AND f.archived=1)
        ORDER BY m.id DESC LIMIT 20""",
        project,
    )
    result = []
    for row in rows:
        text = store.clean(row["content"])
        key = hashlib.sha256(
            f"{project}\n{row['sid']}\n{row['id']}\n{row['created']}\n{text}".encode()
        ).hexdigest()
        result.append(dict(key=key, sid=row["sid"], stamp=row["created"], receipt=text))
    notes = store.rows(
        """SELECT n.mid,n.revision,n.decision,n.next_step,m.sid,t.created FROM project_notes n JOIN messages m ON m.id=n.mid AND m.role='user' JOIN pi_sessions p ON p.sid=m.sid JOIN message_time t ON t.id=m.id WHERE p.project=? AND (n.decision!='' OR n.next_step!='') AND NOT EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=p.sid AND f.archived=1) ORDER BY n.mid DESC LIMIT 10""",
        project,
    )
    for row in notes:
        text = store.clean(
            " · ".join(
                x
                for x in [
                    ("已确认决定：" + row["decision"]) if row["decision"] else "",
                    ("待办：" + row["next_step"]) if row["next_step"] else "",
                ]
                if x
            )
        )
        key = hashlib.sha256(
            f"note:{project}:{row['mid']}:{row['revision']}:{text}".encode()
        ).hexdigest()
        result.append(dict(key=key, sid=row["sid"], stamp=row["created"], receipt=text))
    from core.conversation import parent

    for entry in result:
        entry["sid"] = parent(store.db, entry["sid"])
    return sorted(result, key=lambda row: row["stamp"], reverse=True)[:20]


def selected(store, project, keys):
    if not keys:
        return []
    known = {r["key"]: r for r in recent(store, project)}
    if any(k not in known for k in keys):
        raise ValueError("所选项目回执已失效，请重新选择")
    return [
        {
            "来源": f"项目会话 {known[k]['sid']} · {known[k]['stamp']}",
            "内容": known[k]["receipt"],
        }
        for k in dict.fromkeys(keys)
    ]


def routes(app, store):
    @app.get("/api/projects/{project}/receipts")
    async def receipts(project: str):
        try:
            return recent(store, project)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
