"""目标用例。写入方持有 BEGIN IMMEDIATE，任务和版本仍由 jobs、studio 管理。"""

import hashlib
import json
import re
import time
from datetime import date, datetime

import budget
from core import agenda

SCHEMA = """
CREATE TABLE IF NOT EXISTS goal_state(
 goal INTEGER PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 1, status TEXT DEFAULT '已记录',
 source_mid INTEGER, due_at TEXT DEFAULT '', gap TEXT DEFAULT '', question TEXT DEFAULT '',
 focus TEXT DEFAULT '', pending TEXT DEFAULT '', changes TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS goal_steps(
 id INTEGER PRIMARY KEY, goal_id INTEGER, position INTEGER, title TEXT, status TEXT,
 due_at TEXT, blocked_reason TEXT, acceptance TEXT, revision INTEGER, source_mid INTEGER,
 owner TEXT, UNIQUE(goal_id,position));
CREATE TABLE IF NOT EXISTS step_links(step_id INTEGER,kind TEXT,ref INTEGER,revision INTEGER,
 PRIMARY KEY(step_id,kind,ref));
CREATE TABLE IF NOT EXISTS goal_requests(scope TEXT,request_id TEXT,fingerprint TEXT,result TEXT,
 PRIMARY KEY(scope,request_id));
CREATE TABLE IF NOT EXISTS goal_grants(job INTEGER PRIMARY KEY,goal INTEGER,revision INTEGER,
 fingerprint TEXT, revoked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS goal_choices(sid INTEGER PRIMARY KEY,choices TEXT, command TEXT,mid INTEGER);
CREATE TABLE IF NOT EXISTS goal_context(sid INTEGER PRIMARY KEY,goal INTEGER);
CREATE TABLE IF NOT EXISTS goal_turns(mid INTEGER PRIMARY KEY,goal INTEGER,revision INTEGER);
CREATE TABLE IF NOT EXISTS goal_previews(sid INTEGER PRIMARY KEY,goal INTEGER,revision INTEGER);
CREATE INDEX IF NOT EXISTS goal_source ON goal_state(source_mid);
CREATE INDEX IF NOT EXISTS goal_session ON goals(sid);
CREATE INDEX IF NOT EXISTS goal_drafts ON drafts(goal);
"""
TABLES = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SCHEMA))
CLOSED = ("已取消", "已完成", "暂停")


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def once(store, scope, request, apply):
    key = request.request_id
    if not key:
        return apply()
    digest = fingerprint(request.model_dump())
    saved = store.db.execute(
        "SELECT * FROM goal_requests WHERE scope=? AND request_id=?", (scope, key)
    ).fetchone()
    if saved:
        if digest != saved["fingerprint"]:
            raise Conflict("请求编号已用于其他操作")
        return json.loads(saved["result"])
    result = apply()
    store.db.execute(
        "INSERT INTO goal_requests VALUES(?,?,?,?)",
        (scope, key, digest, json.dumps(result, ensure_ascii=False)),
    )
    return result


class Conflict(ValueError):
    pass


def register(store, sid, title, prompt, fmt, mid, due="", question=""):
    db = store.db
    ident = db.execute(
        "INSERT INTO goals(sid,title,plan) VALUES(?,?,?)", (sid, title, prompt)
    ).lastrowid
    db.execute(
        "INSERT INTO goal_state(goal,source_mid,due_at,question,status) VALUES(?,?,?,?,?)",
        (ident, mid, due, question, "待澄清" if question else "已记录"),
    )
    draft = db.execute(
        "INSERT INTO drafts(sid,title,format,goal) VALUES(?,?,?,?)",
        (sid, title, fmt, ident),
    ).lastrowid
    return dict(sid=sid, draft=draft, goal=ident)


def reminders(store, g):
    return store.rows(
        """SELECT id,text,due,cron FROM jobs WHERE sid=? AND kind='reminder'
                        AND status='等待中' ORDER BY due,id""",
        g["sid"],
    )


def legacy_step(body):
    lines = body.splitlines()
    for i, line in enumerate(lines):
        if re.search(r"下一步|待办|接下来|下一项|\[ \]", line):
            text = re.sub(
                r"^\s*[-*# ]*(?:下一步|待办|接下来|下一项|\[ \])[ ：:]*", "", line
            ).strip()
            return (
                "待确认 · "
                + (
                    text
                    or next((v for v in lines[i + 1 :] if v.strip()), "查看最新成果")
                )[:120]
            )
    return "待确认 · 查看最新成果，确认下一步"


def managed_source(store, mid):
    # 独立 Store（未挂载工作台）也会读取兴趣证据。
    return bool(
        store.rows(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_state'"
        )
        and store.rows(
            "SELECT 1 FROM goal_state WHERE source_mid=? UNION ALL SELECT 1 FROM goal_turns WHERE mid=?",
            mid,
            mid,
        )
    )


def valid_source(store, g):
    from recall import signature

    mid = g["source_mid"]
    if not mid:
        return True
    row = store.db.execute(
        "SELECT content FROM messages WHERE id=? AND sid=? AND role='user'",
        (mid, g["sid"]),
    ).fetchone()
    if not row or row[0] not in (g["plan"], g["title"] + "\n" + g["plan"]):
        return False
    digest = signature(f"会话 {g['sid']} · 消息 {mid}", row[0])
    return not store.rows("SELECT 1 FROM excluded WHERE digest=?", digest)


def read(store, ident):
    rows = store.rows(
        """SELECT g.*,s.source_mid,coalesce(s.revision,0) revision,
        coalesce(s.status,'待确认') status, coalesce(s.due_at,'') due_at,coalesce(s.gap,'') gap,
        coalesce(s.question,'') question,coalesce(s.focus,'') focus,coalesce(s.pending,'') pending,
        coalesce(s.changes,'[]') changes,d.id draft,coalesce(max(v.revision),0) version,v.body
        FROM goals g LEFT JOIN goal_state s ON g.id=s.goal LEFT JOIN drafts d ON d.goal=g.id
        LEFT JOIN versions v ON d.id=v.draft WHERE g.id=? GROUP BY g.id""",
        ident,
    )
    if not rows:
        raise ValueError("目标不存在")
    g = rows[0]
    body = g.pop("body")
    g["changes"] = json.loads(g["changes"])
    g["reminders"] = reminders(store, g)
    g["steps"] = store.rows(
        "SELECT * FROM goal_steps WHERE goal_id=? ORDER BY position", ident
    )
    g["limit"] = "本机模板 · 0 元"
    jobs = store.rows(
        """SELECT j.id,j.status,j.provider,j.runs,j.result FROM jobs j JOIN writing w ON j.id=w.job
        WHERE w.draft=? ORDER BY j.id DESC LIMIT 1""",
        g["draft"],
    )
    if jobs:
        j = jobs[0]
        cap = budget.config(store)["per_task"]
        g["limit"] = "模型每次估算上限 " + (str(cap) if cap else "未设置，可能计费")
        g["job"] = {k: j[k] for k in ("id", "status", "runs", "provider")}
        if j["status"] == "失败":
            g["job"]["error"] = j["result"][:180]
        if g["status"] == "执行中":
            g["status"] = {"失败": "阻塞", "中断": "结果待核实", "已取消": "阻塞"}.get(
                j["status"], g["status"]
            )
    if g["done"] and g["status"] != "已取消":
        g["status"] = "已完成"
    if not valid_source(store, g):
        g["invalid"] = True
        g["plan"] = "来源已失效"
    if g["steps"]:
        first = g["steps"][0]
        link = store.db.execute(
            "SELECT ref,revision FROM step_links WHERE step_id=? AND kind='draft'",
            (first["id"],),
        ).fetchone()
        if first["status"] == "已完成" and (
            not link
            or link["ref"] != g["draft"]
            or link["revision"] != g["version"]
            or not body
        ):
            g["status"] = "阻塞" if g["status"] not in CLOSED else g["status"]
            first["status"] = "来源失效"
            g["invalid"] = True
        elif first["status"] == "执行中" and g["status"] != "执行中":
            first["status"] = (
                g["status"]
                if g["status"] in CLOSED or g["status"] == "结果待核实"
                else "阻塞"
            )
    if g["status"] in CLOSED or g.get("invalid"):
        step = "来源失效" if g.get("invalid") else g["status"]
    elif g["pending"]:
        step = "确认改期至 " + g["pending"]
    elif g["changes"]:
        step = "确认是否调整独立提醒"
    elif g["status"] == "结果待核实":
        step = "核实上次执行和费用后再决定是否重试"
    elif g["status"] == "阻塞" and not g["gap"] and jobs and j["status"] == "失败":
        step = "核对失败原因，确认授权后重试"
    elif g["status"] == "执行中":
        step = "等待后台只读任务返回"
    elif g["question"]:
        step = g["question"]
    elif g["gap"]:
        step = "补充" + g["gap"] + "，可先核对初稿中的占位项"
    elif body and not g["steps"]:
        step = legacy_step(body)
    elif body:
        step = "查看初稿，确认是否完成"
    else:
        step = "选择生成计划和初稿"
    g["step"] = step
    g["evidence"] = f"已存本机 · v{g['version']}" if body else "尚未出稿"
    return g


def listing(store, active=False):
    sql = "SELECT id FROM goals"
    if active:
        sql += " WHERE done=0 AND NOT EXISTS(SELECT 1 FROM session_flags f WHERE f.sid=goals.sid AND f.archived=1)"
    result = [read(store, x["id"]) for x in store.rows(sql + " ORDER BY id DESC")]
    if not active:
        return result
    return sorted(
        (g for g in result if g["status"] not in CLOSED and not g.get("invalid")),
        key=lambda g: (
            not (g["pending"] or g["changes"] or g["question"]),
            g["due_at"] or "9999",
        ),
    )


def revise(store, ident, **changes):
    db = store.db
    db.execute(
        "INSERT OR IGNORE INTO goal_state(goal,revision,status) VALUES(?,0,'待确认')",
        (ident,),
    )
    fields = "".join(f",{name}=?" for name in changes)
    db.execute(
        "UPDATE goal_state SET revision=revision+1" + fields + " WHERE goal=?",
        (*changes.values(), ident),
    )
    if "status" in changes:
        db.execute(
            "UPDATE goals SET done=? WHERE id=?",
            (int(changes["status"] in ("已完成", "已取消")), ident),
        )


def steps(store, g):
    for n, (title, acceptance, owner) in enumerate(
        [
            ("拟定初稿", "保存一份可编辑的初稿", "灵儿"),
            ("核对材料", "补齐" + (g["gap"] or "待核对项") + "并核实来源", "用户"),
            ("验收交付", "用户确认完成，不联系外部人员", "用户"),
        ],
        1,
    ):
        store.db.execute(
            """INSERT OR IGNORE INTO goal_steps(goal_id,position,title,status,due_at,
            blocked_reason,acceptance,revision,source_mid,owner) VALUES(?,?,?,?,?,?,?,1,?,?)""",
            (
                g["id"],
                n,
                title,
                "执行中" if n == 1 else ("阻塞" if n == 2 and g["gap"] else "待确认"),
                g["due_at"] if n == 3 else "",
                g["gap"] if n == 2 else "",
                acceptance,
                g["source_mid"],
                owner,
            ),
        )


def saved(store, ident, draft, version):
    g = read(store, ident)
    if not g["steps"]:
        revise(store, ident)
        return
    store.db.execute(
        "UPDATE goal_steps SET status='已完成',revision=revision+1 WHERE goal_id=? AND position=1",
        (ident,),
    )
    store.db.execute(
        "INSERT OR REPLACE INTO step_links SELECT id,'draft',?,? FROM goal_steps WHERE goal_id=? AND position=1",
        (draft, version, ident),
    )
    if g["status"] in CLOSED:
        revise(store, ident)
        return
    revise(
        store,
        ident,
        status="阻塞" if g["gap"] else "待验收",
        question="" if g["gap"] else "初稿是否符合要求？",
    )


def compose(g):
    if g["focus"] == "性能":
        return (
            "# 客户演示 · 性能验证\n\n1. 先演示从提交请求到结果返回的完整流程。\n"
            "2. 固定同一数据集和并发量，对照基线展示吞吐与 P95 延迟。\n"
            "3. 标出适用范围与瓶颈，未经核对不作性能承诺。\n\n待补：性能数据、测试环境与来源。"
        )
    if g["focus"] == "实施周期":
        return (
            "# 客户演示 · 实施周期\n\n1. 说明范围与上线条件。\n2. 展示接入、联调与验收三个里程碑。\n"
            "3. 对齐依赖与风险，未确认前不承诺日期。\n\n待补：各阶段工期与依据。"
        )
    return f"# {g['title']}\n\n目标与限制：{g['plan']}\n\n## 准备\n列出可核实的材料与出处。\n\n## 交付\n逐项对照目标检查结果，记录未决问题。"


def generate_local(store, g, focus=""):
    import studio

    if g["status"] == "待澄清" and not focus:
        raise ValueError(g["question"])
    if g["version"] or g["status"] in ("执行中", "结果待核实"):
        raise ValueError("初稿已存在或正在生成，请打开已有产物")
    gap = {"性能": "性能数据", "实施周期": "各阶段工期"}.get(focus, "")
    # 初稿保存时统一推进版本，外层事务失败时计划和版本一起回滚。
    store.db.execute(
        "INSERT OR IGNORE INTO goal_state(goal,revision) VALUES(?,0)", (g["id"],)
    )
    store.db.execute(
        "UPDATE goal_state SET focus=?,gap=?,status='待确认',question='' WHERE goal=?",
        (focus, gap, g["id"]),
    )
    g = read(store, g["id"])
    steps(store, g)
    studio.save_version(store, g["draft"], 0, compose(g), "用户选择本机生成")


def grant_digest(store, j):
    return fingerprint(
        [
            j["text"],
            j["provider"],
            store.model_config(j["provider"]),
            budget.config(store),
        ]
    )


def authorize(store, ident, job):
    g = read(store, ident)
    if g["status"] in CLOSED or g.get("invalid"):
        raise ValueError("目标已停止或来源失效，不能启动生成")
    steps(store, g)
    revise(store, ident, status="执行中", question="")
    j = store.rows("SELECT * FROM jobs WHERE id=?", job)[0]
    store.db.execute(
        "INSERT INTO goal_grants(job,goal,revision,fingerprint) VALUES(?,?,?,?)",
        (job, ident, g["revision"] + 1, grant_digest(store, j)),
    )
    store.db.execute(
        "INSERT INTO step_links SELECT id,'job',?,? FROM goal_steps WHERE goal_id=? AND position=1",
        (job, j["runs"] + 1, ident),
    )


def validate_job(store, j):
    row = store.db.execute(
        """SELECT d.goal,w.revision input,a.revision,a.revoked,a.fingerprint FROM writing w
        JOIN drafts d ON d.id=w.draft LEFT JOIN goal_grants a ON a.job=w.job AND a.goal=d.goal
        WHERE w.job=? AND d.goal IS NOT NULL""",
        (j["id"],),
    ).fetchone()
    if not row:
        if store.rows("SELECT 1 FROM goal_grants WHERE job=?", j["id"]):
            raise ValueError("目标引用失效，请重新确认")
        return
    g = read(store, row["goal"])
    if (
        row["revoked"]
        or row["revision"] != g["revision"]
        or row["input"] != g["version"]
        or g["status"] in CLOSED
        or g.get("invalid")
        or row["fingerprint"] != grant_digest(store, j)
    ):
        raise ValueError("目标授权、模型、预算或输入已变化，请重新确认")


def revoke(store, ident):
    store.db.execute("UPDATE goal_grants SET revoked=1 WHERE goal=?", (ident,))
    store.db.execute(
        """UPDATE jobs SET status='已取消' WHERE status IN ('等待中','运行中') AND id IN
        (SELECT job FROM writing JOIN drafts ON drafts.id=writing.draft WHERE drafts.goal=?)""",
        (ident,),
    )


def propose(g, due):
    try:
        target = date.fromisoformat(due)
    except ValueError as exc:
        raise ValueError("请使用年-月-日格式") from exc
    if target < date.today() or target.year > 2999 or due == g["due_at"]:
        raise ValueError("请选择新的未来日期")
    changes = []
    for j in g["reminders"]:
        if j["cron"]:
            continue
        old = datetime.fromtimestamp(j["due"])
        shift = target - (
            date.fromisoformat(g["due_at"]) if g["due_at"] else old.date()
        )
        new = old + shift
        if new.timestamp() > time.time() and new != old:
            if (
                datetime.fromtimestamp(new.timestamp()) != new
                or new.replace(fold=1).timestamp() != new.timestamp()
            ):
                raise ValueError("当地时间因夏令时缺失或重复，请另行调整提醒")
            changes.append(
                dict(id=j["id"], text=j["text"], before=j["due"], after=new.timestamp())
            )
    return json.dumps(changes, ensure_ascii=False)


def set_step(store, g, step_id, done):
    step = next((s for s in g["steps"] if s["id"] == step_id), None)
    if not step or done is None or g.get("invalid"):
        raise ValueError("请核对目标和步骤")
    if step["position"] == 1:
        raise ValueError("初稿完成状态以实际保存的版本为准")
    if step["position"] == 3:
        return apply(store, g, "done" if done else "resume")
    if g["status"] in CLOSED or g["status"] == "执行中" or not g["version"] or g["gap"]:
        raise ValueError("请先核实当前状态和材料缺口")
    status = "已完成" if done else "待确认"
    if step["status"] != status:
        store.db.execute(
            "UPDATE goal_steps SET status=?,revision=revision+1 WHERE id=?",
            (status, step_id),
        )
        revise(
            store,
            g["id"],
            question="初稿是否符合要求？" if done else "补充材料是否已核实？",
        )
        store.audit(g["sid"], f"目标步骤 #{step_id}", status)
    return read(store, g["id"])


def apply(store, g, action, *, due="", gap="", focus="", material=""):
    ident = g["id"]
    db = store.db
    if g["status"] in CLOSED and action not in ("resume", "cancel", "done"):
        raise ValueError("目标已停止，请先重新打开")
    if g.get("invalid") and action not in ("cancel", "pause", "done"):
        raise ValueError("目标来源失效，请核实后再操作")
    if action == "generate":
        generate_local(store, g, focus)
    elif action in ("done", "pause", "cancel"):
        status = {"done": "已完成", "pause": "暂停", "cancel": "已取消"}[action]
        if g["status"] in ("已完成", "已取消") and status != g["status"]:
            raise ValueError("目标已结束")
        if status != g["status"]:
            revoke(store, ident)
            revise(
                store,
                ident,
                status=status,
                pending="",
                changes="[]",
            )
            if action in ("done", "cancel"):
                from core import quality_events

                quality_events.record(
                    store,
                    "delegation",
                    "success" if action == "done" else "cancelled",
                    evidence=bool(g.get("version") and not g.get("invalid")),
                )
            if action == "done":
                db.execute(
                    "UPDATE goal_steps SET status='已完成',revision=revision+1 WHERE goal_id=? AND position=3",
                    (ident,),
                )
    elif action == "resume":
        if g["status"] in CLOSED:
            status = "待澄清" if g["question"] and not g["version"] else "已记录"
            if g["version"]:
                status = "阻塞" if g["gap"] else "待验收"
            revise(store, ident, status=status)
            db.execute(
                "UPDATE goal_steps SET status='待确认',revision=revision+1 WHERE goal_id=? AND position=3 AND status='已完成'",
                (ident,),
            )
    elif action == "propose":
        changes = propose(g, due)
        if gap and gap != g["gap"]:
            db.execute(
                "UPDATE goal_steps SET blocked_reason=?,status='阻塞',revision=revision+1 WHERE goal_id=? AND position=2",
                (gap, ident),
            )
            revise(
                store,
                ident,
                pending=due,
                changes=changes,
                gap=gap,
                status="阻塞",
                question="",
            )
        else:
            revise(store, ident, pending=due, changes=changes)
    elif action == "confirm_date" and g["pending"]:
        if date.fromisoformat(g["pending"]) < date.today():
            raise ValueError("日期已过，请重新提议")
        db.execute(
            "UPDATE goal_steps SET due_at=?,revision=revision+1,status='待确认' WHERE goal_id=? AND position=3",
            (g["pending"], ident),
        )
        revise(store, ident, pending="", due_at=g["pending"])
    elif action == "confirm_reminders" and g["changes"] and not g["pending"]:
        for change in g["changes"]:
            if not agenda.reschedule(
                db,
                change["id"],
                change["text"],
                change["before"],
                change["after"],
                g["sid"],
            ):
                raise ValueError("提醒已变化或日期已过，未改动任何提醒")
        revise(store, ident, changes="[]")
    elif action == "reject" and (g["pending"] or g["changes"]):
        revise(store, ident, pending="", changes="[]")
    elif action == "supply" and material.strip() and g["version"]:
        import studio

        body = db.execute(
            "SELECT body FROM versions WHERE draft=? AND revision=?",
            (g["draft"], g["version"]),
        ).fetchone()[0]
        db.execute("UPDATE goal_state SET gap='' WHERE goal=?", (ident,))
        db.execute(
            "UPDATE goal_steps SET blocked_reason='',status='待验收',revision=revision+1 WHERE goal_id=? AND position=2",
            (ident,),
        )
        studio.save_version(
            store,
            g["draft"],
            g["version"],
            body + "\n\n用户补充（待核实）：\n" + material,
            "补材料",
        )
    else:
        raise ValueError("没有匹配的待确认操作")
    store.audit(g["sid"], f"目标 #{ident}", action)
    return read(store, ident)
