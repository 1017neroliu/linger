from datetime import date, datetime, timezone

import pytest

from storage import Store
from core import calendar_local as cal


def event(uid, fields):
    return f"BEGIN:VEVENT\nUID:{uid}\nSUMMARY:同名会议\n{fields}\nEND:VEVENT\n"


def sample():
    return (
        "BEGIN:VCALENDAR\nVERSION:2.0\n"
        + event(
            "a",
            "DTSTART;TZID=America/New_York:20260307T090000\nDURATION:PT1H\nRRULE:FREQ=DAILY;COUNT=5\nEXDATE:20260309T130000Z",
        )
        + event("a", "RECURRENCE-ID:20260310T130000Z\nSTATUS:CANCELLED")
        + event("a", "RECURRENCE-ID:20260311T130000Z\nDTSTART:20260311T151000Z")
        + event(
            "a",
            "RECURRENCE-ID;TZID=Asia/Shanghai:20260308T210000\nDTSTART:20260308T130000Z\nDURATION:PT1H",
        )
        + event("b", "DTSTART:20260308T133000Z\nDTEND:20260308T143000Z")
        + "END:VCALENDAR"
    )


def test_events():
    rows = cal.expand(sample(), date(2026, 3, 7))
    assert [
        datetime.fromtimestamp(r[0], timezone.utc).strftime("%d %H:%M") for r in rows
    ] == ["07 14:00", "08 13:00", "08 13:30", "11 15:10"]


@pytest.mark.parametrize(
    "text",
    [
        "invalid",
        sample().replace("America/New_York", "X/Y"),
        sample().replace("DAILY", "SECONDLY"),
    ],
)
def test_bad_calendar(text):
    with pytest.raises(ValueError):
        cal.expand(text, date(2026, 3, 7))


def test_import_restart_disconnect(tmp_path):
    s = Store(tmp_path)
    day = date(2026, 3, 8)
    rows = cal.expand(sample(), day)
    cal.replace(s.db, rows, day)
    s.db.close()
    s = Store(tmp_path)
    result = cal.query(s.db, day)
    assert result["updated"] and all(r["conflict"] for r in result["events"])
    assert len(result["events"]) == 2
    assert "未知" in cal.query(s.db, date(2030, 1, 1))["coverage"]
    cal.replace(s.db, None, day)
    assert "未连接" in cal.query(s.db, day)["coverage"]
    assert not s.rows("SELECT * FROM ics_events")
    s.db.close()
