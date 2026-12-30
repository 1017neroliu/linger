import asyncio
from datetime import datetime

import pytest

import followup
from core import proactive
from memory import turn_topics
from recall import signature
from test_proactive import local, add, goals_fixture
from test_stage3 import scenario

NOW = datetime(2026, 12, 29, 12).timestamp()


@pytest.mark.parametrize(
    "ending",
    [
        "表弟已经找到工作了",
        "表弟找到工作了，谢谢你",
        "先别再提表弟找工作了",
        "表弟已经入职了，不用再跟进他的求职了",
    ],
)
def test_stop_queued_and_reopen(tmp_path, ending):
    s = local(tmp_path)
    add(s, "表弟最近在找工作", NOW - 1800)
    add(s, "我最近在找工作", NOW - 1600)
    turn_topics.ingest(s, NOW)
    assert len(proactive.rank(s, NOW)) == 2
    add(s, ending, NOW)
    turn_topics.ingest(s, NOW)
    assert [item["topic"] for item in proactive.rank(s, NOW)] == ["我找工作"]
    add(s, "表弟最近在找工作", NOW + 10)
    turn_topics.ingest(s, NOW + 900)
    assert len(proactive.rank(s, NOW + 900)) == 1
    add(s, "请重新关注表弟的求职", NOW + 1000)
    turn_topics.ingest(s, NOW + 2000)
    assert len(proactive.rank(s, NOW + 2000)) == 2


@pytest.mark.parametrize(
    "text",
    [
        "如果表弟已经找到工作了怎么办",
        "“表弟找到工作了”是例句",
        "表弟不是还没找到工作吗？",
        "表妹找到工作了",
        "表弟找到工作了吗？",
    ],
)
def test_no_false_stop(tmp_path, text):
    s = local(tmp_path)
    mid = add(s, "表弟最近在找工作", NOW - 1800)
    add(s, text, NOW)
    turn_topics.ingest(s, NOW)
    assert [item["mids"] for item in proactive.rank(s, NOW)] == [[mid]]


def test_pause_and_exclusion(tmp_path):
    s = local(tmp_path)
    add(s, "我喜欢摄影", NOW - 86400)
    text = "摄影这周先放放"
    mid = add(s, text, NOW)
    turn_topics.ingest(s, NOW)
    assert not turn_topics.aggregate(s, NOW)
    assert not followup.candidate(s, datetime.fromtimestamp(NOW).isoformat())
    assert turn_topics.aggregate(s, NOW + 7 * 86400)
    s.db.execute(
        "INSERT INTO excluded VALUES(?)", (signature(f"会话 1 · 消息 {mid}", text),)
    )
    assert not s.rows("SELECT * FROM followup_state WHERE source_mid=?", mid)


def test_review_http(tmp_path):
    async def check(c, get, post, wait):
        state = await get("proactive")
        assert not state["enabled"] and not state["eligible"]
        assert (await c.post("proactive", json={"enabled": True})).status_code == 409

    asyncio.run(scenario(tmp_path, check))


def test_goal_queue_rechecks_stop_and_source(tmp_path):
    s = local(tmp_path)
    mid = goals_fixture(s, NOW)
    proactive.review(s, NOW)
    later = NOW + 7 * 86400
    proactive.configure(s, later, True)
    s.db.execute(
        "UPDATE goal_steps SET status='阻塞',blocked_reason='缺少作品集',revision=2"
    )
    assert proactive.prepare(s, later + 10)
    add(s, "先别再提表弟找工作了", later + 11)
    assert not proactive.deliver(s, later + 12, "定时检查")
    assert not s.rows("SELECT * FROM activity_items")
    s.db.execute(
        "INSERT INTO excluded VALUES(?)",
        (signature(f"会话 1 · 消息 {mid}", "表弟最近在找工作"),),
    )
    assert not s.rows("SELECT * FROM proactive_review WHERE mid=?", mid)
    assert s.rows("SELECT 1 FROM followup_state WHERE state='blocked'")


def test_goal_no_backfill_no_repeat_daily_limit(tmp_path):
    s = local(tmp_path)
    goals_fixture(s, NOW)
    assert not proactive.prepare(s, NOW)
    s.db.execute("UPDATE goal_steps SET due_at='2027-01-14',revision=2")
    assert not proactive.prepare(s, NOW + 90)
    later = NOW + 7 * 86400
    assert any(
        "2027-01-14" in row["reason"] for row in proactive.review(s, later)["items"]
    )
    proactive.configure(s, later, True)
    assert not proactive.deliver(s, later, "启动回补")
    s.db.execute(
        "UPDATE goal_steps SET status='阻塞',blocked_reason='缺少作品集',revision=3"
    )
    assert proactive.prepare(s, later + 1)
    assert "作品集" in proactive.deliver(s, later + 2, "定时检查")[0]
    assert not proactive.prepare(s, later + 3)
    s.db.execute("UPDATE goal_steps SET blocked_reason='缺少证件照',revision=4")
    assert not proactive.deliver(s, later + 400, "定时检查")
    assert len(s.rows("SELECT * FROM activity_items")) == 1


def test_real_http_stop_restart(tmp_path):
    from personal_memory_e2e import service, chat

    with service(tmp_path) as c:
        chat(c, "表弟最近在找工作")
        c.get("proactive").raise_for_status()
        assert c.get("discovery/local-topics").json()[0]["topic"] == "表弟找工作"
        chat(c, "表弟找到工作了，谢谢你")
        state = c.get("proactive").raise_for_status().json()
        assert not state["ready"] and state["states"][0]["subject"] == "表弟"
    with service(tmp_path) as c:
        assert not c.get("discovery/local-topics").json()
        assert not c.get("activity").json()
        chat(c, "请重新关注表弟的求职")
        c.get("proactive").raise_for_status()
        assert c.get("discovery/local-topics").json()[0]["topic"] == "表弟找工作"


@pytest.mark.parametrize("ending", ["已经解决，谢谢", "这件事已办完了", "不用再跟进了"])
def test_implicit_stop(tmp_path, ending):
    s = local(tmp_path)
    add(s, "表弟最近在找工作", NOW - 1800)
    add(s, ending, NOW)
    turn_topics.ingest(s, NOW)
    assert not proactive.rank(s, NOW)


def test_feedback_and_source_cleanup(tmp_path):
    from core.proactive_review import feedback

    s = local(tmp_path)
    mid = goals_fixture(s, NOW)
    proactive.review(s, NOW)
    later = NOW + 7 * 86400
    proactive.configure(s, later, True)
    s.db.execute("UPDATE goal_steps SET due_at='2027-01-20'")
    (row,) = proactive.review(s, later + 1)["items"]
    assert not feedback(s, later + 2, row["id"], "later")["ready"]
    assert not proactive.prepare(s, later + 3601)
    assert proactive.deliver(s, later + 3603, "定时检查")
    assert s.rows("SELECT * FROM activity_items")
    s.db.execute(
        'UPDATE messages SET content="已删除",role="notice" WHERE id=?', (mid,)
    )
    assert not s.rows("SELECT * FROM activity_items")
    assert not s.rows("SELECT * FROM proactive_review")


def test_legacy_cursor_and_reference(tmp_path):
    import discovery

    s = local(tmp_path)
    add(s, "表弟最近在找工作", NOW - 1800)
    turn_topics.ingest(s, NOW)
    old = add(s, "先别再提表弟找工作了", NOW - 1200)
    discovery.state_set(s, "turn_cursor", old)
    s.db.execute("DELETE FROM discovery_state WHERE key='followup_cursor_v1'")
    assert not proactive.rank(s, NOW)
    add(s, "请重新关注表弟的求职", NOW)
    add(s, "表妹正在求职", NOW)
    add(s, "这件事已经解决了", NOW + 1)
    state = proactive.review(s, NOW + 1000)
    assert len(state["states"]) == 2 and all(
        r["state"] == "clarify" for r in state["states"]
    )
    assert not state["items"]


def test_note_and_muted_source(tmp_path):
    from storage import atomic

    s = local(tmp_path)
    now = datetime.fromtimestamp(NOW).isoformat()
    note = "跟进：表弟的求职"
    atomic(s.memory / "MEMORY.md", note)
    assert followup.candidate(s, now)
    s.db.execute(
        "INSERT INTO discovery_muted VALUES(?,?,?)", ("表弟找工作", NOW + 600, "屏蔽")
    )
    assert not followup.candidate(s, now)
    s.db.execute("DELETE FROM discovery_muted")
    s.db.execute("INSERT INTO excluded VALUES(?)", (signature("MEMORY.md:1", note),))
    assert not followup.candidate(s, now)


def test_feedback_retains_block_and_explicit_reminder(tmp_path):
    from core.proactive_review import feedback
    from jobs import Jobs

    s = local(tmp_path)
    Jobs(s)
    s.db.execute(
        "INSERT INTO jobs(sid,kind,text,status,due) VALUES(1,'reminder','表弟面试','等待中',?)",
        (NOW + 60,),
    )
    mid = add(s, "表弟最近在找工作", NOW - 1800)
    (item,) = proactive.review(s, NOW)["items"]
    feedback(s, NOW, item["id"], "blocked")
    s.db.execute("DELETE FROM messages WHERE id=?", (mid,))
    add(s, "表弟最近在找工作", NOW + 1)
    assert not proactive.rank(s, NOW + 1000)
    assert s.rows("SELECT 1 FROM jobs WHERE kind='reminder' AND status='等待中'")
    assert s.rows(
        "SELECT 1 FROM followup_state WHERE source_mid IS NULL AND state='blocked'"
    )


@pytest.mark.parametrize("text", ["别再提表弟了", "他入职了", "表弟这周先放放"])
def test_only_named_subject_pauses(tmp_path, text):
    s = local(tmp_path)
    add(s, "表弟最近在找工作", NOW - 1700)
    add(s, "我正在求职", NOW - 1300)
    add(s, text, NOW)
    assert [r["topic"] for r in proactive.rank(s, NOW)] == ["我找工作"]


def test_ordinary_interest_review_only(tmp_path):
    s = local(tmp_path)
    add(s, "我喜欢摄影", NOW - 1800)
    (item,) = proactive.review(s, NOW)["items"]
    assert item["topic"] == "摄影" and not item["ready"]
    assert not proactive.deliver(s, NOW, "定时检查")
