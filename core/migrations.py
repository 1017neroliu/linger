"""增量迁移只追加版本，失败时回滚当前版本。"""

import sqlite3
from core import decision_events

STEPS = {
    1: (
        "CREATE TABLE ics_source(id INTEGER PRIMARY KEY CHECK(id=1), updated REAL, start TEXT, stop TEXT, failed INTEGER NOT NULL)",
        "CREATE TABLE ics_events(start REAL NOT NULL, stop REAL NOT NULL, title TEXT NOT NULL, all_day INTEGER NOT NULL)",
        "CREATE INDEX ics_start ON ics_events(start)",
    ),
    2: decision_events.MIGRATION,
}


def upgrade(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS linger_migrations(version INTEGER PRIMARY KEY, applied TEXT NOT NULL)"
    )
    for version, statements in STEPS.items():
        db.execute("BEGIN IMMEDIATE")
        try:
            if not db.execute(
                "SELECT 1 FROM linger_migrations WHERE version=?", (version,)
            ).fetchone():
                for sql in statements:
                    db.execute(sql)
                db.execute(
                    "INSERT INTO linger_migrations VALUES(?,CURRENT_TIMESTAMP)",
                    (version,),
                )
            db.commit()
        except BaseException:
            db.rollback()
            raise
