"""SQLite workspace migration, literal full-text queries and bounded retention."""

import re
import time


def migrate_library(db):
    db.execute("ALTER TABLE artifacts ADD COLUMN stt_model TEXT")
    db.execute("ALTER TABLE artifacts ADD COLUMN stt_ms INTEGER")
    db.execute("ALTER TABLE artifacts ADD COLUMN delivery_revoked INTEGER NOT NULL DEFAULT 0")
    db.execute("ALTER TABLE artifacts ADD COLUMN restored_at REAL")
    db.execute("ALTER TABLE artifacts ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
    db.execute("ALTER TABLE artifacts ADD COLUMN trashed_at REAL")
    db.execute("ALTER TABLE results ADD COLUMN processing_ms INTEGER")
    db.execute("UPDATE artifacts SET trashed_at=? WHERE trashed=1", (time.time(),))
    db.execute("CREATE INDEX library_page ON artifacts(trashed)")
    db.execute("CREATE INDEX favorite_page ON artifacts(trashed,favorite)")
    db.execute("CREATE INDEX retention_trash ON artifacts(trashed,trashed_at)")
    db.execute(
        "CREATE INDEX retention_history ON artifacts(trashed,favorite,coalesce(restored_at,created_at))"
    )
    db.execute("CREATE INDEX jobs_artifact ON jobs(artifact_id)")
    db.execute("CREATE VIRTUAL TABLE artifact_fts USING fts5(body, tokenize='unicode61')")
    db.execute("""CREATE VIEW searchable AS SELECT a.rowid AS rid,
                  coalesce(a.original_text,a.legacy_text) || char(10) ||
                  coalesce((SELECT group_concat(r.text,char(10)) FROM results r
                            WHERE r.artifact_id=a.id),'') AS body
                  FROM artifacts a WHERE a.trashed=0""")
    db.execute("INSERT INTO artifact_fts(rowid,body) SELECT rid,body FROM searchable")
    for name, event, rid in (
        ("insert_source", "AFTER INSERT ON artifacts", "new.rowid"),
        ("trash_source", "AFTER UPDATE OF trashed ON artifacts", "new.rowid"),
        ("delete_source", "AFTER DELETE ON artifacts", "old.rowid"),
        (
            "insert_result",
            "AFTER INSERT ON results",
            "(SELECT rowid FROM artifacts WHERE id=new.artifact_id)",
        ),
        (
            "edit_result",
            "AFTER UPDATE OF text ON results",
            "(SELECT rowid FROM artifacts WHERE id=new.artifact_id)",
        ),
        (
            "delete_result",
            "AFTER DELETE ON results",
            "(SELECT rowid FROM artifacts WHERE id=old.artifact_id)",
        ),
    ):
        db.execute(f"""CREATE TRIGGER {name} {event} BEGIN
                       DELETE FROM artifact_fts WHERE rowid={rid};
                       INSERT INTO artifact_fts(rowid,body) SELECT rid,body FROM searchable WHERE rid={rid};
                       END""")
    db.execute("PRAGMA user_version=3")


def search_expression(query):
    return " AND ".join(f'"{word}"*' for word in re.findall(r"[^\W_]+", query[:256])[:24])


def trash(db, ids, now):
    db.executemany(
        """UPDATE artifacts SET trashed=1,trashed_at=?,delivery_revoked=1
                      WHERE id=? AND trashed=0""",
        ((now, key) for key in ids),
    )
    # Restoring an item must never reauthorize an old inference or pending delivery.
    db.executemany(
        """UPDATE jobs SET processing='cancelled' WHERE artifact_id=?
                      AND processing IN ('queued','transforming','transcribing','capturing')""",
        ((key,) for key in ids),
    )


def purge(db, ids):
    for key in ids:
        if not db.execute("SELECT 1 FROM artifacts WHERE id=? AND trashed=1", (key,)).fetchone():
            continue
        db.execute("DELETE FROM attempts WHERE job_id IN (SELECT id FROM jobs WHERE artifact_id=?)", (key,))
        db.execute("DELETE FROM jobs WHERE artifact_id=?", (key,))
        db.execute("DELETE FROM results WHERE artifact_id=?", (key,))
        db.execute("DELETE FROM artifacts WHERE id=?", (key,))


def maintain(db, history_days, trash_days, now):
    db.execute("BEGIN IMMEDIATE")
    if history_days:
        expired = db.execute(
            """SELECT id FROM artifacts WHERE trashed=0 AND favorite=0
                                AND coalesce(restored_at,created_at) < ?
                                AND NOT EXISTS (SELECT 1 FROM jobs WHERE artifact_id=artifacts.id
                                                AND delivery='dispatching') LIMIT 100""",
            (now - history_days * 86400,),
        ).fetchall()
        trash(db, [row[0] for row in expired], now)
    expired = db.execute(
        "SELECT id FROM artifacts WHERE trashed=1 AND trashed_at <= ? LIMIT 100",
        (now - trash_days * 86400,),
    ).fetchall()
    purge(db, [row[0] for row in expired])
