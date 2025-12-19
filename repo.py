from __future__ import annotations

import calendar as _cal
import datetime as _dt
import math
from collections import defaultdict

from app.db import Database
from app.timeutil import now_utc_epoch


# =============================================================================
# USERS / AUDIT
# =============================================================================

def audit(db: Database, actor_name: str, action: str, details: str = "") -> None:
    db.execute(
        "INSERT INTO audit_log (created_at_utc, actor_name, action, details) VALUES (?,?,?,?);",
        (now_utc_epoch(), actor_name, action, details),
    )
    db.commit()


def list_users(db: Database, include_inactive: bool = False) -> list[dict]:
    if include_inactive:
        rows = db.execute(
            "SELECT id, name, role, active FROM users ORDER BY role DESC, name ASC;"
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT id, name, role, active FROM users WHERE active=1 ORDER BY role DESC, name ASC;"
        ).fetchall()
    return [dict(r) for r in rows]


def list_active_users(db: Database) -> list[dict]:
    rows = db.execute(
        "SELECT id, name, role FROM users WHERE active=1 ORDER BY role DESC, name ASC;"
    ).fetchall()
    return [dict(r) for r in rows]


def create_user(db: Database, name: str) -> None:
    db.execute("INSERT INTO users (name, role, active) VALUES (?, 'USER', 1);", (name,))
    db.commit()


def deactivate_user(db: Database, user_id: int) -> None:
    db.execute("UPDATE users SET active=0 WHERE id=?;", (int(user_id),))
    db.commit()


def reactivate_user(db: Database, user_id: int) -> None:
    db.execute("UPDATE users SET active=1 WHERE id=?;", (int(user_id),))
    db.commit()


def rename_user(db: Database, user_id: int, new_name: str) -> None:
    db.execute("UPDATE users SET name=? WHERE id=?;", (new_name, int(user_id)))
    db.commit()


def hard_delete_user_if_allowed(db: Database, user_id: int) -> tuple[bool, str]:
    """
    Delete allowed if only memberships exist.
    Not allowed if leave marks/logs or oncall marks exist.
    """
    user_id = int(user_id)

    has_leave = db.execute("SELECT 1 FROM leave_marks WHERE user_id=? LIMIT 1;", (user_id,)).fetchone()
    if has_leave:
        return False, "Nem törölhető: van szabadság jelölése."

    has_leave_log = db.execute("SELECT 1 FROM leave_log WHERE user_id=? LIMIT 1;", (user_id,)).fetchone()
    if has_leave_log:
        return False, "Nem törölhető: van szabadság naplója."

    has_oncall = db.execute("SELECT 1 FROM oncall_marks WHERE user_id=? LIMIT 1;", (user_id,)).fetchone()
    if has_oncall:
        return False, "Nem törölhető: van készenlét jelölése."

    db.execute("DELETE FROM users WHERE id=?;", (user_id,))
    db.commit()
    return True, "Törölve."


# =============================================================================
# DEFAULT YEAR (app_settings)
# =============================================================================

def get_default_year(db: Database) -> int:
    row = db.execute("SELECT value FROM app_settings WHERE key='default_year';").fetchone()
    if not row:
        return _dt.date.today().year
    try:
        return int(row["value"])
    except Exception:
        return _dt.date.today().year


def set_default_year(db: Database, year: int) -> None:
    db.execute(
        "INSERT INTO app_settings(key, value) VALUES('default_year', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value;",
        (str(int(year)),),
    )
    db.commit()


# =============================================================================
# CALENDAR: holidays + overrides
# =============================================================================

def _easter_sunday(year: int) -> _dt.date:
    # Meeus/Jones/Butcher
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return _dt.date(year, month, day)


def _hungary_auto_holidays(year: int) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    fixed = [
        (1, 1, "Újév"),
        (3, 15, "Nemzeti ünnep"),
        (5, 1, "A munka ünnepe"),
        (8, 20, "Államalapítás ünnepe"),
        (10, 23, "Nemzeti ünnep"),
        (11, 1, "Mindenszentek"),
        (12, 25, "Karácsony"),
        (12, 26, "Karácsony 2. nap"),
    ]
    for m, d, name in fixed:
        out.append((_dt.date(year, m, d).isoformat(), name))

    easter = _easter_sunday(year)
    out.append(((easter - _dt.timedelta(days=2)).isoformat(), "Nagypéntek"))
    out.append(((easter + _dt.timedelta(days=1)).isoformat(), "Húsvéthétfő"))
    out.append(((easter + _dt.timedelta(days=50)).isoformat(), "Pünkösdhétfő"))
    return out


def calendar_load_holidays_auto(db: Database, year: int) -> int:
    year = int(year)
    holidays = _hungary_auto_holidays(year)
    changed = 0
    for ymd, name in holidays:
        cur = db.execute(
            """
            INSERT INTO holiday_auto(year, date, name)
            VALUES (?,?,?)
            ON CONFLICT(year, date) DO UPDATE SET name=excluded.name;
            """,
            (year, ymd, name),
        )
        changed += cur.rowcount or 0
    db.commit()
    return changed


def calendar_upsert_override(db: Database, year: int, ymd: str, day_type: str, note: str = "") -> None:
    day_type = (day_type or "").strip().upper()
    if day_type not in ("WORKDAY", "HOLIDAY"):
        raise ValueError("day_type must be WORKDAY or HOLIDAY")
    db.execute(
        """
        INSERT INTO calendar_override(year, date, day_type, note)
        VALUES (?,?,?,?)
        ON CONFLICT(year, date) DO UPDATE SET
            day_type=excluded.day_type,
            note=excluded.note;
        """,
        (int(year), ymd, day_type, note or ""),
    )
    db.commit()


def calendar_delete_override(db: Database, year: int, ymd: str) -> None:
    db.execute("DELETE FROM calendar_override WHERE year=? AND date=?;", (int(year), ymd))
    db.commit()


def calendar_list_effective_days(db: Database, year: int) -> list[dict]:
    year = int(year)

    auto = db.execute(
        "SELECT date, name FROM holiday_auto WHERE year=? ORDER BY date;",
        (year,),
    ).fetchall()
    auto_map = {r["date"]: r["name"] for r in auto}

    overrides = db.execute(
        "SELECT date, day_type, note FROM calendar_override WHERE year=? ORDER BY date;",
        (year,),
    ).fetchall()
    ov_map = {r["date"]: (r["day_type"], r["note"]) for r in overrides}

    out: list[dict] = []
    for d, (dtp, note) in ov_map.items():
        out.append({"date": d, "day_type": dtp, "source": "OVERRIDE", "name_or_note": note or ""})
    for d, name in auto_map.items():
        if d in ov_map:
            continue
        out.append({"date": d, "day_type": "HOLIDAY", "source": "AUTO", "name_or_note": name or ""})

    out.sort(key=lambda r: r["date"])
    return out


def get_day_type(db: Database, year: int, iso_date: str) -> str:
    year = int(year)
    row = db.execute(
        "SELECT day_type FROM calendar_override WHERE year=? AND date=?;",
        (year, iso_date),
    ).fetchone()
    if row:
        return str(row["day_type"])

    d = _dt.date.fromisoformat(iso_date)
    if d.weekday() >= 5:
        return "HOLIDAY"

    row2 = db.execute(
        "SELECT 1 FROM holiday_auto WHERE year=? AND date=?;",
        (year, iso_date),
    ).fetchone()
    if row2:
        return "HOLIDAY"
    return "WORKDAY"


def get_day_types_for_month(db: Database, year: int, month: int) -> dict[str, str]:
    year = int(year)
    month = int(month)
    _, last_day = _cal.monthrange(year, month)
    out: dict[str, str] = {}
    for day in range(1, last_day + 1):
        iso = _dt.date(year, month, day).isoformat()
        out[iso] = get_day_type(db, year, iso)
    return out


# =============================================================================
# MODULE MEMBERSHIP
# =============================================================================

def membership_get_year(db: Database, year: int) -> dict:
    year = int(year)
    rows = db.execute(
        "SELECT module, user_id FROM module_membership WHERE year=?;",
        (year,),
    ).fetchall()
    out = {"LEAVE": set(), "ONCALL": set()}
    for r in rows:
        mod = str(r["module"])
        if mod in out:
            out[mod].add(int(r["user_id"]))
    return out


def membership_set_year(db: Database, year: int, module: str, user_ids: set[int]) -> None:
    year = int(year)
    module = (module or "").strip().upper()
    if module not in ("LEAVE", "ONCALL"):
        raise ValueError("module must be LEAVE or ONCALL")

    db.execute("DELETE FROM module_membership WHERE year=? AND module=?;", (year, module))
    db.executemany(
        "INSERT INTO module_membership(year, module, user_id) VALUES (?,?,?);",
        [(year, module, int(uid)) for uid in sorted(user_ids)],
    )
    db.commit()


def is_user_in_module(db: Database, year: int, module: str, user_id: int) -> bool:
    year = int(year)
    module = (module or "").strip().upper()
    user_id = int(user_id)
    m = membership_get_year(db, year)
    ids = m.get(module, set())
    return user_id in set(ids)


# =============================================================================
# LEAVE BALANCES
# =============================================================================

def get_leave_balances_for_year(db: Database, year: int) -> list[dict]:
    year = int(year)
    rows = db.execute(
        """
        SELECT u.id AS user_id, u.name,
               COALESCE(lb.base_quota_days, 0) AS base_quota_days,
               COALESCE(lb.carryover_days, 0) AS carryover_days,
               COALESCE(lb.note, '') AS note
        FROM users u
        LEFT JOIN leave_balances lb
               ON lb.user_id = u.id AND lb.year = ?
        WHERE u.role='USER'
        ORDER BY u.name;
        """,
        (year,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_leave_balance_for_user_year(db: Database, year: int, user_id: int) -> dict:
    year = int(year)
    user_id = int(user_id)

    rows = get_leave_balances_for_year(db, year)
    for r in rows:
        if int(r.get("user_id", -1)) == user_id:
            base = float(r.get("base_quota_days", 0) or 0)
            carry = float(r.get("carryover_days", 0) or 0)
            rr = dict(r)
            rr["total_quota_days"] = base + carry
            return rr

    return {
        "year": year,
        "user_id": user_id,
        "base_quota_days": 0.0,
        "carryover_days": 0.0,
        "total_quota_days": 0.0,
        "note": "",
    }


def upsert_leave_balance(db: Database, year: int, user_id: int, base: float, carry: float, actor_name: str) -> None:
    year = int(year)
    user_id = int(user_id)
    base = float(base or 0)
    carry = float(carry or 0)

    db.execute(
        """
        INSERT INTO leave_balances(year, user_id, base_quota_days, carryover_days, note)
        VALUES (?,?,?,?, COALESCE((SELECT note FROM leave_balances WHERE year=? AND user_id=?), ''))
        ON CONFLICT(year, user_id) DO UPDATE SET
            base_quota_days=excluded.base_quota_days,
            carryover_days=excluded.carryover_days;
        """,
        (year, user_id, base, carry, year, user_id),
    )
    db.commit()
    try:
        audit(db, actor_name, "LEAVE_BALANCE_UPSERT", f"year={year}, user_id={user_id}, base={base}, carry={carry}")
    except Exception:
        pass


# =============================================================================
# LEAVE: module users, marks, summaries
# =============================================================================

def list_leave_module_users(db: Database, year: int) -> list[dict]:
    member_ids = membership_get_year(db, int(year)).get("LEAVE", set())
    if not member_ids:
        return []
    q_marks = ",".join("?" for _ in member_ids)
    rows = db.execute(
        f"SELECT id, name, role, active FROM users WHERE id IN ({q_marks}) AND active=1 ORDER BY name ASC;",
        tuple(member_ids),
    ).fetchall()
    return [dict(r) for r in rows]


def get_leave_marks_for_month(db: Database, year: int, month: int) -> dict[tuple[int, str], str]:
    year = int(year)
    month = int(month)
    start = _dt.date(year, month, 1)
    end = _dt.date(year, month, _cal.monthrange(year, month)[1]).isoformat()

    rows = db.execute(
        "SELECT user_id, date, mark FROM leave_marks WHERE year=? AND date>=? AND date<=?;",
        (year, start.isoformat(), end),
    ).fetchall()
    out: dict[tuple[int, str], str] = {}
    for r in rows:
        out[(int(r["user_id"]), str(r["date"]))] = str(r["mark"] or "")
    return out


def set_leave_mark(db: Database, year: int, user_id: int, iso_date: str, mark: str, actor_name: str) -> None:
    """
    Upsert leave mark. Works with shared DB mixed schemas:
      - updated_at_utc OR updated_at
      - updated_by OR updated_by_name
    """
    year = int(year)
    user_id = int(user_id)
    mark = (mark or "").strip().upper()
    if mark not in ("", "SZ", "X", "HO", "IT"):
        raise ValueError(f"Érvénytelen leave mark: {mark!r}")

    now = now_utc_epoch()
    actor = (actor_name or "").strip()

    try:
        db.execute(
            """
            INSERT INTO leave_marks(year, user_id, date, mark, updated_at_utc, updated_by)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(year, user_id, date) DO UPDATE SET
                mark=excluded.mark,
                updated_at_utc=excluded.updated_at_utc,
                updated_by=excluded.updated_by;
            """,
            (year, user_id, iso_date, mark, now, actor),
        )
        db.commit()
        return
    except Exception:
        pass

    try:
        db.execute(
            """
            INSERT INTO leave_marks(year, user_id, date, mark, updated_at_utc, updated_by_name)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(year, user_id, date) DO UPDATE SET
                mark=excluded.mark,
                updated_at_utc=excluded.updated_at_utc,
                updated_by_name=excluded.updated_by_name;
            """,
            (year, user_id, iso_date, mark, now, actor),
        )
        db.commit()
        return
    except Exception:
        pass

    try:
        db.execute(
            """
            INSERT INTO leave_marks(year, user_id, date, mark, updated_at, updated_by)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(year, user_id, date) DO UPDATE SET
                mark=excluded.mark,
                updated_at=excluded.updated_at,
                updated_by=excluded.updated_by;
            """,
            (year, user_id, iso_date, mark, now, actor),
        )
        db.commit()
        return
    except Exception:
        pass

    try:
        db.execute(
            """
            INSERT INTO leave_marks(year, user_id, date, mark, updated_at, updated_by_name)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(year, user_id, date) DO UPDATE SET
                mark=excluded.mark,
                updated_at=excluded.updated_at,
                updated_by_name=excluded.updated_by_name;
            """,
            (year, user_id, iso_date, mark, now, actor),
        )
        db.commit()
        return
    except Exception:
        pass

    db.execute(
        """
        INSERT INTO leave_marks(year, user_id, date, mark)
        VALUES (?,?,?,?)
        ON CONFLICT(year, user_id, date) DO UPDATE SET
            mark=excluded.mark;
        """,
        (year, user_id, iso_date, mark),
    )
    db.commit()

    try:
        audit(db, actor, "LEAVE_MARK_SET", f"{year} {iso_date} user_id={user_id} mark={mark}")
    except Exception:
        pass


def leave_summary_for_year_and_month(db: Database, year: int, month: int) -> list[dict]:
    year = int(year)
    month = int(month)

    users = list_leave_module_users(db, year)
    user_ids = [int(u["id"]) for u in users]

    marks = get_leave_marks_for_month(db, year, month)
    out_by_uid: dict[int, dict] = {
        uid: {"user_id": uid, "used_days": 0.0, "ho_days": 0.0, "it_days": 0.0}
        for uid in user_ids
    }

    for (uid, _d), m in marks.items():
        uid = int(uid)
        if uid not in out_by_uid:
            continue
        key = (m or "").strip().upper()
        if key in ("X", "SZ"):
            out_by_uid[uid]["used_days"] += 1.0
        elif key == "HO":
            out_by_uid[uid]["ho_days"] += 1.0
        elif key == "IT":
            out_by_uid[uid]["it_days"] += 1.0

    return [out_by_uid[uid] for uid in user_ids]


def leave_summary_for_year(db: Database, year: int) -> list[dict]:
    year = int(year)

    users = list_leave_module_users(db, year)
    user_ids = [int(u["id"]) for u in users]

    total: dict[int, dict] = {
        uid: {"user_id": uid, "used_days": 0.0, "ho_days": 0.0, "it_days": 0.0}
        for uid in user_ids
    }

    for m in range(1, 13):
        rows = leave_summary_for_year_and_month(db, year, m)
        for r in rows:
            uid = int(r["user_id"])
            if uid not in total:
                continue
            total[uid]["used_days"] += float(r.get("used_days", 0) or 0)
            total[uid]["ho_days"] += float(r.get("ho_days", 0) or 0)
            total[uid]["it_days"] += float(r.get("it_days", 0) or 0)

    return [total[uid] for uid in user_ids]


# =============================================================================
# ONCALL profile (employee_profile_year) + exclusions
# =============================================================================

TEAM_COLORS = ("green", "yellow", "red", "blue", "gray")
SHIFT_TYPES = ("H_H", "H_P", "P_H", "H_P_H")


def get_employee_profile(db: Database, year: int, user_id: int) -> dict:
    year = int(year)
    user_id = int(user_id)
    row = db.execute(
        """
        SELECT year, user_id, team_color, shift_type, rotation_weeks, COALESCE(note,'') AS note
        FROM employee_profile_year
        WHERE year=? AND user_id=?;
        """,
        (year, user_id),
    ).fetchone()

    if row:
        return dict(row)

    return {
        "year": year,
        "user_id": user_id,
        "team_color": "gray",
        "shift_type": "H_H",
        "rotation_weeks": 0,
        "note": "",
    }


def upsert_employee_profile(
    db: Database,
    year: int,
    user_id: int,
    *,
    team_color: str,
    shift_type: str,
    rotation_weeks: int,
    actor_name: str = "",
    note: str = "",
) -> None:
    year = int(year)
    user_id = int(user_id)
    team_color = (team_color or "gray").strip().lower()
    shift_type = (shift_type or "H_H").strip().upper()
    rotation_weeks = max(0, min(50, int(rotation_weeks or 0)))
    note = (note or "").strip()

    if team_color not in TEAM_COLORS:
        team_color = "gray"
    if shift_type not in SHIFT_TYPES:
        shift_type = "H_H"

    db.execute(
        """
        INSERT INTO employee_profile_year(year, user_id, team_color, shift_type, rotation_weeks, note)
        VALUES (?,?,?,?,?,?)
        ON CONFLICT(year, user_id) DO UPDATE SET
            team_color=excluded.team_color,
            shift_type=excluded.shift_type,
            rotation_weeks=excluded.rotation_weeks,
            note=excluded.note;
        """,
        (year, user_id, team_color, shift_type, rotation_weeks, note),
    )
    db.commit()
    try:
        audit(db, actor_name or "", "ONCALL_PROFILE_UPSERT", f"year={year} user_id={user_id} team={team_color} shift={shift_type} rot={rotation_weeks}")
    except Exception:
        pass


def list_employee_excl_ranges(db: Database, year: int, user_id: int) -> list[dict]:
    year = int(year)
    user_id = int(user_id)
    rows = db.execute(
        """
        SELECT id, year, user_id, date_from, date_to, COALESCE(note,'') AS note
        FROM employee_excl_range
        WHERE year=? AND user_id=?
        ORDER BY date_from, date_to;
        """,
        (year, user_id),
    ).fetchall()
    return [dict(r) for r in rows]


def add_employee_excl_range(
    db: Database,
    year: int,
    user_id: int,
    *,
    start_date: str,
    end_date: str,
    actor_name: str = "",
    note: str = "",
) -> None:
    year = int(year)
    user_id = int(user_id)
    start_date = str(start_date)
    end_date = str(end_date)
    note = (note or "").strip()

    db.execute(
        """
        INSERT INTO employee_excl_range(year, user_id, date_from, date_to, note)
        VALUES (?,?,?,?,?);
        """,
        (year, user_id, start_date, end_date, note),
    )
    db.commit()
    try:
        audit(db, actor_name or "", "ONCALL_EXCL_RANGE_ADD", f"year={year} user_id={user_id} {start_date}->{end_date} {note}")
    except Exception:
        pass


def delete_employee_excl_range(db: Database, excl_id: int, actor_name: str = "") -> None:
    excl_id = int(excl_id)
    db.execute("DELETE FROM employee_excl_range WHERE id=?;", (excl_id,))
    db.commit()
    try:
        audit(db, actor_name or "", "ONCALL_EXCL_RANGE_DEL", f"id={excl_id}")
    except Exception:
        pass


def list_employee_excl_weeks(db: Database, year: int, user_id: int) -> list[int]:
    year = int(year)
    user_id = int(user_id)
    rows = db.execute(
        """
        SELECT week_no
        FROM employee_excl_week
        WHERE year=? AND user_id=?
        ORDER BY week_no;
        """,
        (year, user_id),
    ).fetchall()
    return [int(r["week_no"]) for r in rows]


def set_employee_excl_weeks(
    db: Database,
    year: int,
    user_id: int,
    weeks_set: set[int],
    actor_name: str = "",
) -> None:
    year = int(year)
    user_id = int(user_id)
    weeks = sorted({int(w) for w in weeks_set if 1 <= int(w) <= 53})

    db.execute("DELETE FROM employee_excl_week WHERE year=? AND user_id=?;", (year, user_id))
    db.executemany(
        "INSERT INTO employee_excl_week(year, user_id, week_no) VALUES (?,?,?);",
        [(year, user_id, w) for w in weeks],
    )
    db.commit()
    try:
        audit(db, actor_name or "", "ONCALL_EXCL_WEEKS_SET", f"year={year} user_id={user_id} weeks={weeks}")
    except Exception:
        pass


def copy_employee_profiles_year(
    db: Database,
    *,
    from_year: int,
    to_year: int,
    only_user_ids: set[int] | None = None,
    actor_name: str = "",
) -> int:
    from_year = int(from_year)
    to_year = int(to_year)
    if from_year == to_year:
        return 0

    params: list = [from_year]
    extra = ""
    if only_user_ids is not None:
        if not only_user_ids:
            return 0
        marks = ",".join("?" for _ in only_user_ids)
        extra = f" AND user_id IN ({marks})"
        params.extend([int(x) for x in sorted(only_user_ids)])

    rows = db.execute(
        f"""
        SELECT user_id, team_color, shift_type, rotation_weeks, COALESCE(note,'') AS note
        FROM employee_profile_year
        WHERE year=? {extra};
        """,
        tuple(params),
    ).fetchall()

    n = 0
    for r in rows:
        upsert_employee_profile(
            db,
            to_year,
            int(r["user_id"]),
            team_color=str(r["team_color"]),
            shift_type=str(r["shift_type"]),
            rotation_weeks=int(r["rotation_weeks"]),
            actor_name=actor_name,
            note=str(r["note"] or ""),
        )
        n += 1
    return n


def get_oncall_excluded_days_for_month(
    db: Database, year: int, month: int, user_ids: list[int]
) -> set[tuple[int, str]]:
    """
    For highlighting only:
    Returns set of (user_id, 'YYYY-MM-DD') excluded by:
      - employee_excl_range date_from..date_to
      - employee_excl_week (ISO week_no)
    Limited to month + user_ids.
    """
    year = int(year)
    month = int(month)
    user_ids = [int(u) for u in user_ids if int(u) > 0]
    if not user_ids:
        return set()

    first = _dt.date(year, month, 1)
    last = _dt.date(year, month, _cal.monthrange(year, month)[1])

    placeholders = ",".join(["?"] * len(user_ids))

    # range exclusions overlapping this month
    rows = db.execute(
        f"""
        SELECT user_id, date_from, date_to
        FROM employee_excl_range
        WHERE year=?
          AND user_id IN ({placeholders})
          AND NOT (date_to < ? OR date_from > ?);
        """,
        (year, *user_ids, first.isoformat(), last.isoformat()),
    ).fetchall()

    out: set[tuple[int, str]] = set()

    for r in rows:
        uid = int(r["user_id"])
        d1 = _dt.date.fromisoformat(str(r["date_from"]))
        d2 = _dt.date.fromisoformat(str(r["date_to"]))
        if d1 < first:
            d1 = first
        if d2 > last:
            d2 = last
        cur = d1
        while cur <= d2:
            out.add((uid, cur.isoformat()))
            cur += _dt.timedelta(days=1)

    # week exclusions
    wrows = db.execute(
        f"""
        SELECT user_id, week_no
        FROM employee_excl_week
        WHERE year=?
          AND user_id IN ({placeholders});
        """,
        (year, *user_ids),
    ).fetchall()

    weeks_by_user: dict[int, set[int]] = defaultdict(set)
    for r in wrows:
        weeks_by_user[int(r["user_id"])].add(int(r["week_no"]))

    if weeks_by_user:
        cur = first
        while cur <= last:
            iso_week = int(cur.isocalendar().week)
            iso = cur.isoformat()
            for uid, wset in weeks_by_user.items():
                if iso_week in wset:
                    out.add((uid, iso))
            cur += _dt.timedelta(days=1)

    return out


# =============================================================================
# ONCALL marks + calc
# =============================================================================

def list_oncall_marks_for_month(db: Database, year: int, month: int) -> dict[tuple[int, str], str]:
    year = int(year)
    month = int(month)
    first = _dt.date(year, month, 1)
    last = _dt.date(year, month, _cal.monthrange(year, month)[1])
    rows = db.execute(
        """
        SELECT user_id, date, mark_type
        FROM oncall_marks
        WHERE year=? AND date BETWEEN ? AND ?;
        """,
        (year, first.isoformat(), last.isoformat()),
    ).fetchall()
    out: dict[tuple[int, str], str] = {}
    for r in rows:
        out[(int(r["user_id"]), str(r["date"]))] = str(r["mark_type"])
    return out


def save_oncall_mark(db: Database, year: int, user_id: int, iso_date: str, mark_type: str, actor_name: str) -> None:
    year = int(year)
    user_id = int(user_id)
    mt = (mark_type or "").strip().upper()
    if mt not in ("", "START", "FULL", "END"):
        raise ValueError(f"Érvénytelen mark_type: {mark_type!r}")

    db.execute(
        """
        INSERT INTO oncall_marks(year, user_id, date, mark_type, updated_at_utc, updated_by_name)
        VALUES (?,?,?,?,?,?)
        ON CONFLICT(year, user_id, date) DO UPDATE SET
            mark_type=excluded.mark_type,
            updated_at_utc=excluded.updated_at_utc,
            updated_by_name=excluded.updated_by_name;
        """,
        (year, user_id, iso_date, mt, now_utc_epoch(), actor_name),
    )
    db.commit()


def _hours_to_minutes_floor(hours_decimal: float) -> int:
    return int(math.floor(hours_decimal * 60.0))


ONCALL_MINUTES = {
    ("START", "WORKDAY"): _hours_to_minutes_floor(8.17),
    ("START", "HOLIDAY"): _hours_to_minutes_floor(16.5),
    ("FULL", "WORKDAY"): _hours_to_minutes_floor(15.67),
    ("FULL", "HOLIDAY"): _hours_to_minutes_floor(24.0),
    ("END", "WORKDAY"): _hours_to_minutes_floor(7.5),
    ("END", "HOLIDAY"): _hours_to_minutes_floor(7.5),
    ("", "WORKDAY"): 0,
    ("", "HOLIDAY"): 0,
}


def calc_oncall_minutes_for_day(db: Database, year: int, iso_date: str, mark_type: str) -> int:
    day_type = get_day_type(db, int(year), iso_date)
    mt = (mark_type or "").strip().upper()
    if mt not in ("", "START", "FULL", "END"):
        mt = ""
    return ONCALL_MINUTES[(mt, day_type)]


def get_oncall_minutes_year_by_month_for_users(
    db: Database, year: int, user_ids: list[int]
) -> dict[tuple[int, int], int]:
    if not user_ids:
        return {}
    year = int(year)
    placeholders = ",".join(["?"] * len(user_ids))
    rows = db.execute(
        f"""
        SELECT user_id, date, mark_type
        FROM oncall_marks
        WHERE year=?
          AND user_id IN ({placeholders});
        """,
        (year, *[int(u) for u in user_ids]),
    ).fetchall()

    out: dict[tuple[int, int], int] = defaultdict(int)
    for r in rows:
        uid = int(r["user_id"])
        iso = str(r["date"])
        month = int(iso[5:7])
        out[(uid, month)] += calc_oncall_minutes_for_day(db, year, iso, str(r["mark_type"]))
    return dict(out)


def get_oncall_minutes_year_total_for_users(db: Database, year: int, user_ids: list[int]) -> dict[int, int]:
    bym = get_oncall_minutes_year_by_month_for_users(db, year, user_ids)
    out: dict[int, int] = {int(uid): 0 for uid in user_ids}
    for (uid, _m), mins in bym.items():
        out[int(uid)] = out.get(int(uid), 0) + int(mins)
    return out


def get_oncall_minutes_month_for_users(db: Database, year: int, month: int, user_ids: list[int]) -> dict[int, int]:
    bym = get_oncall_minutes_year_by_month_for_users(db, int(year), user_ids)
    out: dict[int, int] = {int(uid): 0 for uid in user_ids}
    for uid in user_ids:
        out[int(uid)] = int(bym.get((int(uid), int(month)), 0))
    return out


def format_minutes_hhmm(minutes: int) -> str:
    minutes = max(0, int(minutes))
    return f"{minutes // 60}:{minutes % 60:02d}"


def list_oncall_eligible_users_sorted_by_team(db: Database, year: int) -> list[dict]:
    year = int(year)
    member_ids = membership_get_year(db, year).get("ONCALL", set())
    if not member_ids:
        return []

    q_marks = ",".join("?" for _ in member_ids)
    rows = db.execute(
        f"""
        SELECT u.id, u.name, u.role, u.active,
               COALESCE(ep.team_color, 'gray') AS team_color
        FROM users u
        LEFT JOIN employee_profile_year ep
               ON ep.year = ? AND ep.user_id = u.id
        WHERE u.id IN ({q_marks}) AND u.active=1
        ORDER BY team_color ASC, u.name ASC;
        """,
        (year, *tuple(sorted(member_ids))),
    ).fetchall()
    return [dict(r) for r in rows]


def is_saturday(db: Database, year: int, iso_date: str) -> bool:
    d = _dt.date.fromisoformat(iso_date)
    return d.weekday() == 5


def is_sunday(db: Database, year: int, iso_date: str) -> bool:
    d = _dt.date.fromisoformat(iso_date)
    return d.weekday() == 6
# =============================================================================
# ONCALL VERSIONS (year snapshot of oncall_marks only)
# =============================================================================

def oncall_versions_list(db: Database, year: int) -> list[dict]:
    year = int(year)
    rows = db.execute(
        """
        SELECT id, year, name, note, created_at_utc, created_by_name
        FROM oncall_version
        WHERE year=?
        ORDER BY id DESC;
        """,
        (year,),
    ).fetchall()
    return [dict(r) for r in rows]


def oncall_version_create(
    db: Database,
    *,
    year: int,
    name: str,
    actor_name: str = "",
    note: str = "",
) -> int:
    year = int(year)
    name = (name or "").strip()
    if not name:
        raise ValueError("A verzió neve kötelező.")
    note = (note or "").strip()
    actor_name = (actor_name or "").strip()

    created_at = now_utc_epoch()

    cur = db.execute(
        """
        INSERT INTO oncall_version(year, name, note, created_at_utc, created_by_name)
        VALUES (?,?,?,?,?);
        """,
        (year, name, note, created_at, actor_name),
    )
    version_id = int(cur.lastrowid)

    # snapshot oncall_marks for this year
    db.execute(
        """
        INSERT INTO oncall_version_marks(version_id, year, user_id, date, mark_type)
        SELECT ?, year, user_id, date, mark_type
        FROM oncall_marks
        WHERE year=?;
        """,
        (version_id, year),
    )
    db.commit()

    try:
        audit(db, actor_name, "ONCALL_VERSION_CREATE", f"year={year} id={version_id} name={name}")
    except Exception:
        pass

    return version_id


def oncall_version_restore(db: Database, *, version_id: int, actor_name: str = "") -> None:
    version_id = int(version_id)
    actor_name = (actor_name or "").strip()

    v = db.execute(
        "SELECT id, year, name FROM oncall_version WHERE id=?;",
        (version_id,),
    ).fetchone()
    if not v:
        raise ValueError("Nem létező verzió.")

    year = int(v["year"])

    # Replace oncall_marks for this year with snapshot
    db.execute("DELETE FROM oncall_marks WHERE year=?;", (year,))
    db.execute(
        """
        INSERT INTO oncall_marks(year, user_id, date, mark_type, updated_at_utc, updated_by_name)
        SELECT year, user_id, date, mark_type, ?, ?
        FROM oncall_version_marks
        WHERE version_id=? AND year=?;
        """,
        (now_utc_epoch(), actor_name, version_id, year),
    )
    db.commit()

    try:
        audit(db, actor_name, "ONCALL_VERSION_RESTORE", f"year={year} id={version_id}")
    except Exception:
        pass


def oncall_version_delete(db: Database, *, version_id: int, actor_name: str = "") -> None:
    version_id = int(version_id)
    actor_name = (actor_name or "").strip()

    db.execute("DELETE FROM oncall_version WHERE id=?;", (version_id,))
    db.commit()

    try:
        audit(db, actor_name, "ONCALL_VERSION_DELETE", f"id={version_id}")
    except Exception:
        pass
