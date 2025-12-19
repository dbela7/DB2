from __future__ import annotations

from app.db import Database


def _table_exists(db: Database, name: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?;",
        (name,),
    ).fetchone()
    return bool(row)


def _ensure_column(db: Database, table: str, column: str, alter_sql: str) -> None:
    cols = db.execute(f"PRAGMA table_info({table});").fetchall()
    existing = {r["name"] for r in cols}
    if column not in existing:
        db.execute(alter_sql)


def _has_unique_index_exact(db: Database, table: str, cols: list[str]) -> bool:
    """
    True if table has a PRIMARY KEY or UNIQUE index exactly on cols (order-insensitive).
    """
    want = set(cols)

    info = db.execute(f"PRAGMA table_info({table});").fetchall()
    pk_cols = [r["name"] for r in info if int(r["pk"]) > 0]
    if pk_cols and set(pk_cols) == want:
        return True

    idxs = db.execute(f"PRAGMA index_list({table});").fetchall()
    for idx in idxs:
        if int(idx["unique"]) != 1:
            continue
        idx_name = idx["name"]
        cols_rows = db.execute(f"PRAGMA index_info({idx_name});").fetchall()
        idx_cols = [r["name"] for r in cols_rows]
        if set(idx_cols) == want:
            return True
    return False


def _rebuild_oncall_marks_if_needed(db: Database) -> None:
    """
    Ensure oncall_marks has PRIMARY KEY(year, user_id, date) so ON CONFLICT(year,user_id,date) works.
    If not, rebuild table and copy data best-effort.
    """
    if not _table_exists(db, "oncall_marks"):
        return

    ok = _has_unique_index_exact(db, "oncall_marks", ["year", "user_id", "date"])
    if ok:
        return

    db.execute("ALTER TABLE oncall_marks RENAME TO oncall_marks_old;")

    db.execute(
        """
        CREATE TABLE oncall_marks (
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL, -- 'YYYY-MM-DD'
            mark_type TEXT NOT NULL CHECK(mark_type IN ('', 'START','FULL','END')),
            updated_at_utc INTEGER NOT NULL DEFAULT 0,
            updated_by_name TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (year, user_id, date),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    cols = db.execute("PRAGMA table_info(oncall_marks_old);").fetchall()
    old_cols = {r["name"] for r in cols}

    year_col = "year" if "year" in old_cols else None
    user_col = "user_id" if "user_id" in old_cols else None
    date_col = "date" if "date" in old_cols else None
    mark_col = "mark_type" if "mark_type" in old_cols else ("mark" if "mark" in old_cols else None)

    upd_col = "updated_at_utc" if "updated_at_utc" in old_cols else None
    by_col = "updated_by_name" if "updated_by_name" in old_cols else ("updated_by" if "updated_by" in old_cols else None)

    if year_col and user_col and date_col and mark_col:
        db.execute(
            f"""
            INSERT OR IGNORE INTO oncall_marks(year, user_id, date, mark_type, updated_at_utc, updated_by_name)
            SELECT
                {year_col},
                {user_col},
                {date_col},
                UPPER(TRIM(COALESCE({mark_col}, ''))),
                COALESCE({upd_col}, 0) AS updated_at_utc,
                COALESCE({by_col}, '') AS updated_by_name
            FROM oncall_marks_old;
            """
        )

    db.commit()


def init_schema(db: Database) -> None:
    # --- Users / Roles ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL CHECK(role IN ('ADMIN','USER')),
            active INTEGER NOT NULL DEFAULT 1
        );
        """
    )

    # --- Lock ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS app_lock (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            locked_by_user_id INTEGER,
            locked_by_name TEXT,
            locked_at_utc INTEGER,
            heartbeat_at_utc INTEGER,
            FOREIGN KEY(locked_by_user_id) REFERENCES users(id)
        );
        """
    )

    # --- Audit ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at_utc INTEGER NOT NULL,
            actor_name TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT
        );
        """
    )

    # --- App settings ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )

    # --- Calendar ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS holiday_auto (
            year INTEGER NOT NULL,
            date TEXT NOT NULL,
            name TEXT NOT NULL,
            PRIMARY KEY (year, date)
        );
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS calendar_override (
            year INTEGER NOT NULL,
            date TEXT NOT NULL,
            day_type TEXT NOT NULL CHECK(day_type IN ('WORKDAY','HOLIDAY')),
            note TEXT,
            PRIMARY KEY (year, date)
        );
        """
    )

    # --- Module membership ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS module_membership (
            year INTEGER NOT NULL,
            module TEXT NOT NULL CHECK(module IN ('LEAVE','ONCALL')),
            user_id INTEGER NOT NULL,
            PRIMARY KEY (year, module, user_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    # --- Leave ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS leave_marks (
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            mark TEXT NOT NULL CHECK(mark IN ('', 'SZ','X','HO','IT')),
            updated_at_utc INTEGER NOT NULL DEFAULT 0,
            updated_by_name TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (year, user_id, date),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    # MIGRATION: older DB may miss these columns
    _ensure_column(
        db, "leave_marks", "updated_at_utc",
        "ALTER TABLE leave_marks ADD COLUMN updated_at_utc INTEGER NOT NULL DEFAULT 0;"
    )
    _ensure_column(
        db, "leave_marks", "updated_by_name",
        "ALTER TABLE leave_marks ADD COLUMN updated_by_name TEXT NOT NULL DEFAULT '';"
    )

    db.execute(
        """
        CREATE TABLE IF NOT EXISTS leave_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at_utc INTEGER NOT NULL,
            actor_name TEXT NOT NULL,
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            old_mark TEXT NOT NULL,
            new_mark TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    db.execute(
        """
        CREATE TABLE IF NOT EXISTS leave_balances (
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            base_quota_days REAL NOT NULL DEFAULT 0,
            carryover_days REAL NOT NULL DEFAULT 0,
            note TEXT,
            PRIMARY KEY (year, user_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    # Keep legacy columns if any project variant used them
    _ensure_column(
        db, "leave_balances", "annual_quota",
        "ALTER TABLE leave_balances ADD COLUMN annual_quota REAL NOT NULL DEFAULT 0;"
    )
    _ensure_column(
        db, "leave_balances", "carry_over",
        "ALTER TABLE leave_balances ADD COLUMN carry_over REAL NOT NULL DEFAULT 0;"
    )

    # --- ONCALL monthly members ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS oncall_month_members (
            year INTEGER NOT NULL,
            month INTEGER NOT NULL CHECK(month BETWEEN 1 AND 12),
            user_id INTEGER NOT NULL,
            PRIMARY KEY (year, month, user_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    # --- ONCALL profile year (inherit) ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS employee_profile_year (
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            team_color TEXT NOT NULL CHECK(team_color IN ('green','yellow','red','blue','gray')),
            shift_type TEXT NOT NULL CHECK(shift_type IN ('H_H','H_P','P_H','H_P_H')),
            rotation_weeks INTEGER NOT NULL CHECK(rotation_weeks BETWEEN 0 AND 50),
            note TEXT,
            PRIMARY KEY (year, user_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    db.execute(
        """
        CREATE TABLE IF NOT EXISTS employee_excl_range (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            date_from TEXT NOT NULL,
            date_to TEXT NOT NULL,
            note TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS employee_excl_week (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            week_no INTEGER NOT NULL CHECK(week_no BETWEEN 1 AND 53),
            UNIQUE(year, user_id, week_no),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    # --- ONCALL marks ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS oncall_marks (
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            mark_type TEXT NOT NULL CHECK(mark_type IN ('', 'START','FULL','END')),
            updated_at_utc INTEGER NOT NULL DEFAULT 0,
            updated_by_name TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (year, user_id, date),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )

    # --- ONCALL versions (ONLY oncall_marks for a given year) ---
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS oncall_version (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            name TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at_utc INTEGER NOT NULL DEFAULT 0,
            created_by_name TEXT NOT NULL DEFAULT ''
        );
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS oncall_version_marks (
            version_id INTEGER NOT NULL,
            year INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            mark_type TEXT NOT NULL CHECK(mark_type IN ('', 'START','FULL','END')),
            PRIMARY KEY (version_id, year, user_id, date),
            FOREIGN KEY(version_id) REFERENCES oncall_version(id) ON DELETE CASCADE
        );
        """
    )

    # Seed rows
    db.execute("INSERT OR IGNORE INTO app_lock (id) VALUES (1);")
    db.execute("INSERT OR IGNORE INTO users (name, role, active) VALUES ('Admin','ADMIN',1);")
    db.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('default_year', '2026');")

    _rebuild_oncall_marks_if_needed(db)

    db.commit()
