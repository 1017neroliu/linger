import time
from datetime import datetime

import pytest

from core import goal_service, proactive
from jobs import Job, Jobs
from memory import followup_state
from recall import signature
from storage import Store
from test_proactive import local, goals_fixture


@pytest.fixture
def store(tmp_path):
    s = local(tmp_path)
    Jobs(s)
    s.db.execute("INSERT INTO sessions VALUES(2,'普通')")
    yield s
    s.db.close()


def inspect(s, capability, text, sid=1):
    from core.help_diagnostics import describe

    before = s.db.total_changes
    s.db.execute("PRAGMA query_only=ON")
    try:
        card = describe(s, sid, capability, text)
    finally:
        s.db.execute("PRAGMA query_only=OFF")
    assert s.db.total_changes == before
    assert card["summary"] and card["actions"]
    return card


def fire(s, title="喝水", sid=1):
    jobs = Jobs(s)
    ident = jobs.create(Job(sid=sid, text=title, kind="reminder"))["id"]
    s.db.execute("UPDATE jobs SET status='运行中' WHERE id=?", (ident,))
    jobs.commit_result(
        s.rows("SELECT * FROM jobs WHERE id=?", ident)[0], "私密正文", None, "完成"
    )
    return ident


def test_quiet_restart_and_seen(store):
    s = store
    hour = datetime.now().hour
    s.db.execute("UPDATE rhythm SET start=?,end=?", ((hour - 1) % 24, (hour + 2) % 24))
    ident = fire(s)
    s.db.execute("UPDATE rhythm SET start=0,end=0")
    s.db.execute("UPDATE activity_items SET announced=1")
    reopened = Store(s.root)
    try:
        card = inspect(reopened, "notifications.reminders", "为什么没提醒我")
        assert "静默" in card["summary"] and "入箱" in card["summary"]
        assert "未读" in str(card) and "私密正文" not in str(card)
        assert card["actions"][0]["ref"] == ident
        reopened.db.execute("UPDATE activity_items SET seen=1")
        assert "已读" in str(inspect(reopened, "notifications.reminders", "喝水"))
    finally:
        reopened.db.close()


def test_upgrade_cleanup_and_missing_inbox(store):
    s = store
    s.db.execute("DROP TABLE reminder_delivery")
    reopened = Store(s.root)
    reopened.db.close()
    s.db.execute("UPDATE rhythm SET cap=0")
    fire(s)
    assert "关闭" in inspect(s, "notifications.reminders", "为什么没提醒")["summary"]
    s.db.execute("DELETE FROM activity_items")
    assert not s.rows("SELECT * FROM reminder_delivery")
    assert s.rows("SELECT * FROM reminder_occurrences")
    card = inspect(s, "notifications.reminders", "为什么没提醒")
    assert "无法确认" in str(card) and "已入箱" not in str(card)


def test_legacy_and_specific_reminder(store):
    s = store
    first = fire(s, "喝水")
    s.db.execute("DELETE FROM reminder_delivery")
    fire(s, "买菜")
    both = inspect(s, "notifications.reminders", "为什么没提醒")
    assert len([a for a in both["actions"] if a["id"] == "job"]) == 2
    for text in ("喝水怎么没提醒", f"提醒 #{first}"):
        card = inspect(s, "notifications.reminders", text)
        assert card["actions"][0]["ref"] == first and "无法还原" in str(card)
    assert "job" not in str(inspect(s, "notifications.reminders", "#9999"))


def goal(s, title, sid=1):
    mid = s.add(sid, "user", "准备私密正文")
    g = goal_service.register(s, sid, title, "准备私密正文", "md", mid)
    goal_service.generate_local(s, goal_service.read(s, g["goal"]), "性能")
    return g


def test_resume_draft_by_name_and_source(store):
    s = store
    first = goal(s, "客户演示")
    goal(s, "出差计划")
    both = inspect(s, "goals.resume", "上次做到哪了")
    assert len([a for a in both["actions"] if a["id"] == "draft"]) == 2
    card = inspect(s, "goals.resume", "客户演示的初稿")
    assert card["actions"][0]["ref"] == first["draft"]
    assert "性能数据" in str(card) and "v1" in str(card) and "私密正文" not in str(card)
    s.db.execute(
        "INSERT INTO excluded VALUES(?)",
        (signature("会话 1 · 消息 1", "准备私密正文"),),
    )
    card = inspect(s, "goals.resume", "客户演示的初稿")
    assert "draft" not in str(card) and "客户演示" not in str(card)


@pytest.mark.parametrize(
    "mask",
    [
        "INSERT INTO peers VALUES('a','b','c',2)",
        "INSERT INTO pi_sessions VALUES(2,'p','s')",
        "INSERT INTO session_flags VALUES(2,0,1)",
        "INSERT INTO conversation_projects VALUES(1,2,'p',1)",
    ],
)
def test_ordinary_fallback_and_isolation(store, mask):
    s = store
    goal(s, "另一个目标", 2)
    fire(s, "另一个提醒", 2)
    for key in ("goals.resume", "notifications.reminders"):
        assert "另一个" in str(inspect(s, key, "上次"))
    s.db.execute(mask)
    for key in ("goals.resume", "notifications.reminders"):
        assert "另一个" not in str(inspect(s, key, "上次"))


def test_proactive_real_delivery_and_pause(store):
    s = store
    now = time.time()
    s.db.execute("UPDATE rhythm SET start=end")
    mid = goals_fixture(s, now - 604810)
    proactive.review(s, now - 604810)
    proactive.configure(s, now - 3, True)
    s.db.execute("UPDATE goal_steps SET due_at='2027-01-20'")
    assert proactive.deliver(s, now - 1, "定时检查")
    followup_state.set_state(
        s, "表弟", "找工作", "paused", now, scope="goal:1", until=now + 3600
    )
    card = inspect(s, "proactive.followup", "为什么又提表弟")
    assert all(v in str(card) for v in ["表弟", "改期", "暂停", "入箱"])
    assert "表弟最近在找工作" not in str(card)
    s.db.execute("DELETE FROM messages WHERE id=?", (mid,))
    assert "入箱时间" not in str(inspect(s, "proactive.followup", "为什么又提"))


def test_topic_stop_and_resume(store):
    s = store
    now = time.time()
    followup_state.set_state(s, "我", "找工作", "paused", now, until=now - 1)
    followup_state.set_state(s, "表弟", "找工作", "blocked", now)
    card = inspect(s, "proactive.followup", "为什么又提表弟求职")
    assert "停止" in str(card) and "表弟" in str(card) and "恢复" in str(card)
    followup_state.set_state(s, "表弟", "找工作", "active", now)
    assert "已停止" not in str(inspect(s, "proactive.followup", "为什么又提表弟求职"))


def test_select_repeated_by_scheduled_clock(store):
    s = store
    jobs = Jobs(s)
    ident = jobs.create(Job(sid=1, kind="reminder", text="用药", cron="0 * * * *"))[
        "id"
    ]
    for hour, cap in [(9, 0), (11, 3)]:
        due = datetime(2026, 1, 1, hour).timestamp()
        s.db.execute("UPDATE rhythm SET cap=?,start=end", (cap,))
        s.db.execute("UPDATE jobs SET status='运行中',due=?", (due,))
        jobs.commit_result(
            s.rows("SELECT * FROM jobs")[0], "内容", due + 3600, "等待中"
        )
    card = inspect(s, "notifications.reminders", f"2026-01-01 上午九点的提醒 #{ident}")
    assert "09:00:00" in str(card) and "关闭" in card["summary"]
    card = inspect(s, "notifications.reminders", "2026-01-01 11:00 用药")
    assert "允许" in card["summary"]
    assert not any(
        a["id"] == "job"
        for a in inspect(s, "notifications.reminders", "2026-01-01 10:00 用药")[
            "actions"
        ]
    )


def test_unlinked_draft_and_paused_goal(store):
    import studio

    s = store
    ident = s.db.execute(
        "INSERT INTO drafts(sid,title,format) VALUES(1,'招标','md')"
    ).lastrowid
    studio.save_version(s, ident, 0, "私密正文", "")
    g = goal(s, "演示")
    goal_service.revise(s, g["goal"], status="暂停")
    card = inspect(s, "goals.resume", "找回招标草稿")
    assert card["actions"][0]["ref"] == ident and "私密正文" not in str(card)
    card = inspect(s, "goals.resume", f"目标 #{g['goal']} 的草稿")
    assert card["actions"][0]["ref"] == g["draft"] and "暂停" in card["summary"]
    assert "恢复" in str(card) and goal_service.read(s, g["goal"])["status"] == "暂停"


def test_local_review_is_not_delivery(store):
    from test_proactive import add

    s = store
    now = time.time()
    mid = add(s, "我喜欢摄影", now - 1800)
    assert proactive.review(s, now)["items"]
    card = inspect(s, "proactive.followup", "为什么又提摄影")
    assert (
        "摄影" in str(card) and "回看" in card["summary"] and "已入箱" not in str(card)
    )
    s.db.execute(
        "INSERT INTO excluded VALUES(?)",
        (signature(f"会话 1 · 消息 {mid}", "我喜欢摄影"),),
    )
    assert "摄影" not in str(inspect(s, "proactive.followup", "为什么又提摄影"))


def test_diagnostic_write_failure_does_not_break_reminder(store):
    s = store
    s.db.execute(
        "CREATE TRIGGER reject_snapshot BEFORE INSERT ON reminder_delivery BEGIN SELECT RAISE(ABORT,'snapshot'); END"
    )
    fire(s)
    assert len(s.rows("SELECT * FROM reminder_occurrences")) == 1
    assert "无法还原" in inspect(s, "notifications.reminders", "怎么没提醒")["summary"]


def test_scope_and_expiry(store):
    s = store
    g = goal(s, "演示")
    now = time.time()
    followup_state.set_state(s, "我", "演示", "blocked", now, scope=f"goal:{g['goal']}")
    assert "已停止" in str(inspect(s, "proactive.followup", "为什么又提演示"))
    assert "演示" not in str(inspect(s, "proactive.followup", "为什么又提演示", 2))
    s.db.execute(
        "INSERT INTO excluded VALUES(?)",
        (signature("会话 1 · 消息 1", "准备私密正文"),),
    )
    assert "演示" not in str(inspect(s, "proactive.followup", "为什么又提演示"))
    followup_state.set_state(s, "我", "摄影", "paused", now, until=now - 1)
    assert "摄影" not in str(inspect(s, "proactive.followup", "为什么又提摄影"))


def test_cleanup_session_and_job(store):
    s = store
    fire(s)
    other = fire(s, "吃饭", 2)
    s.db.execute("DELETE FROM sessions WHERE id=1")
    assert len(s.rows("SELECT * FROM reminder_delivery")) == 1
    s.db.execute("DELETE FROM jobs WHERE id=?", (other,))
    assert not s.rows("SELECT * FROM reminder_delivery")
    assert len(s.rows("SELECT * FROM reminder_occurrences")) == 2


def test_proactive_without_workbench(tmp_path):
    s = local(tmp_path)
    try:
        followup_state.set_state(s, "表弟", "找工作", "blocked", time.time())
        card = inspect(s, "proactive.followup", "为什么又提表弟求职")
        assert "已停止" in card["summary"]
        assert not s.rows("SELECT 1 FROM sqlite_master WHERE name='jobs'")
    finally:
        s.db.close()
