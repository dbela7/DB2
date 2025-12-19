from __future__ import annotations

from dataclasses import dataclass

from app.db import Database
from app.timeutil import now_utc_epoch


LOCK_TIMEOUT_SECONDS = 5 * 60
HEARTBEAT_INTERVAL_SECONDS = 20


@dataclass
class LockState:
    locked_by_name: str | None
    heartbeat_at_utc: int | None
    locked_at_utc: int | None

    def is_locked(self) -> bool:
        return bool(self.locked_by_name)

    def is_expired(self) -> bool:
        if not self.is_locked():
            return False
        if self.heartbeat_at_utc is None:
            return True
        return (now_utc_epoch() - self.heartbeat_at_utc) > LOCK_TIMEOUT_SECONDS


def get_lock_state(db: Database) -> LockState:
    row = db.execute(
        "SELECT locked_by_name, locked_at_utc, heartbeat_at_utc FROM app_lock WHERE id=1;"
    ).fetchone()
    return LockState(
        locked_by_name=row["locked_by_name"],
        locked_at_utc=row["locked_at_utc"],
        heartbeat_at_utc=row["heartbeat_at_utc"],
    )


def try_acquire_lock(db: Database, user_id: int, user_name: str) -> bool:
    """
    Lock megszerzés.
    Szabály: ha már ugyanaz a user tartja, engedjük be (resume), heartbeat frissítéssel.
    """
    now = now_utc_epoch()

    row = db.execute("SELECT locked_by_name FROM app_lock WHERE id=1;").fetchone()
    if row and row["locked_by_name"] == user_name:
        db.execute(
            "UPDATE app_lock SET heartbeat_at_utc=?, locked_by_user_id=? WHERE id=1;",
            (now, user_id),
        )
        db.commit()
        return True

    cur = db.execute(
        """
        UPDATE app_lock
        SET locked_by_user_id = ?,
            locked_by_name = ?,
            locked_at_utc = ?,
            heartbeat_at_utc = ?
        WHERE id = 1
          AND (
               locked_by_name IS NULL
               OR heartbeat_at_utc IS NULL
               OR (? - heartbeat_at_utc) > ?
          );
        """,
        (user_id, user_name, now, now, now, LOCK_TIMEOUT_SECONDS),
    )
    db.commit()
    return cur.rowcount == 1


def refresh_heartbeat(db: Database, user_name: str) -> None:
    now = now_utc_epoch()
    db.execute(
        "UPDATE app_lock SET heartbeat_at_utc = ? WHERE id=1 AND locked_by_name = ?;",
        (now, user_name),
    )
    db.commit()


def release_lock(db: Database, actor_name: str, reason: str = "Kijelentkezés") -> bool:
    cur = db.execute(
        """
        UPDATE app_lock
        SET locked_by_user_id = NULL,
            locked_by_name = NULL,
            locked_at_utc = NULL,
            heartbeat_at_utc = NULL
        WHERE id=1
          AND locked_by_name = ?;
        """,
        (actor_name,),
    )

    if cur.rowcount == 1:
        db.execute(
            "INSERT INTO audit_log (created_at_utc, actor_name, action, details) VALUES (?,?,?,?);",
            (now_utc_epoch(), actor_name, "LOCK_RELEASE", reason),
        )
        db.commit()
        return True

    db.commit()
    return False


def force_release_lock(db: Database, actor_name: str, reason: str = "Admin feloldás") -> None:
    db.execute(
        """
        UPDATE app_lock
        SET locked_by_user_id = NULL,
            locked_by_name = NULL,
            locked_at_utc = NULL,
            heartbeat_at_utc = NULL
        WHERE id=1;
        """
    )
    db.execute(
        "INSERT INTO audit_log (created_at_utc, actor_name, action, details) VALUES (?,?,?,?);",
        (now_utc_epoch(), actor_name, "LOCK_RELEASE", reason),
    )
    db.commit()