from dataclasses import dataclass
from datetime import date as _date
from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QMessageBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QComboBox,
    QCheckBox,
    QTabWidget,
    QGroupBox,
    QFormLayout,
    QSpinBox,
    QDoubleSpinBox,
    QAbstractItemView,
    QSplitter,
)

from app.db import Database
from app.lock import get_lock_state, force_release_lock
from app.repo import (
    list_users,               # (include_inactive: bool) -> list[dict]
    create_user,
    deactivate_user,
    reactivate_user,
    rename_user,
    hard_delete_user_if_allowed,  # (user_id) -> (ok: bool, reason: str)
    audit,
    # default year
    get_default_year,
    set_default_year,
    # calendar
    calendar_load_holidays_auto,     # (year:int) -> int inserted/updated
    calendar_list_effective_days,    # (year:int) -> list[dict]
    calendar_upsert_override,        # (year:int, ymd:str, day_type:str, note:str)
    calendar_delete_override,        # (year:int, ymd:str)
    # membership
    membership_get_year,             # (year:int) -> dict {'LEAVE': set(ids), 'ONCALL': set(ids)}
    membership_set_year,             # (year:int, module:str, user_ids:set[int])
    # leave balances / quotas
    get_leave_balances_for_year,     # (year:int) -> list[dict]
    upsert_leave_balance,            # (year:int, user_id:int, base:float, carry:float, actor_name:str)
)


YEAR_MIN = 2020
YEAR_MAX = 2040


def _years() -> list[int]:
    return list(range(YEAR_MIN, YEAR_MAX + 1))


def _today_year() -> int:
    return datetime.now().year


def _parse_ymd(s: str) -> Optional[str]:
    """
    Accepts: YYYY-MM-DD
    Returns normalized YYYY-MM-DD or None
    """
    s = (s or "").strip()
    try:
        dt = datetime.strptime(s, "%Y-%m-%d").date()
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return None


@dataclass
class _UserRow:
    id: int
    name: str
    role: str
    active: int


class SettingsWindow(QWidget):
    def __init__(self, db: Database, current_user: dict):
        super().__init__()
        self.db = db
        self.current_user = current_user
        self.is_admin = (current_user.get("role") == "ADMIN")

        self.setWindowTitle("Beállítások")

        root = QVBoxLayout(self)

        # Header
        self.lbl_header = QLabel(f"Bejelentkezve: {current_user['name']} ({current_user['role']})")
        f = QFont()
        f.setBold(True)
        self.lbl_header.setFont(f)
        root.addWidget(self.lbl_header)

        # Tabs
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # Build tabs
        self._tab_general = QWidget()
        self._tab_calendar = QWidget()
        self._tab_membership = QWidget()
        self._tab_balances = QWidget()
        self._tab_users = QWidget()
        self._tab_lock = QWidget()

        self.tabs.addTab(self._tab_general, "Alap")
        self.tabs.addTab(self._tab_calendar, "Naptárnapok")
        self.tabs.addTab(self._tab_membership, "Modulok")
        self.tabs.addTab(self._tab_balances, "Szabadság keretek")
        self.tabs.addTab(self._tab_users, "Felhasználók")
        self.tabs.addTab(self._tab_lock, "Zárolás")

        self._build_general_tab()
        self._build_calendar_tab()
        self._build_membership_tab()
        self._build_balances_tab()
        self._build_users_tab()
        self._build_lock_tab()

        self._apply_permissions()
        self._initial_load_all()

    # -------------------------
    # Common helpers
    # -------------------------

    def _apply_permissions(self) -> None:
        # General
        self.cmb_default_year.setEnabled(self.is_admin)
        self.btn_set_default_year.setEnabled(self.is_admin)

        # Calendar
        self.cmb_cal_year.setEnabled(self.is_admin)
        self.btn_load_holidays.setEnabled(self.is_admin)
        self.txt_override_date.setEnabled(self.is_admin)
        self.cmb_override_type.setEnabled(self.is_admin)
        self.txt_override_note.setEnabled(self.is_admin)
        self.btn_override_save.setEnabled(self.is_admin)
        self.btn_override_delete.setEnabled(self.is_admin)

        # Membership
        self.cmb_mem_year.setEnabled(self.is_admin)
        self.list_mem_leave.setEnabled(self.is_admin)
        self.list_mem_oncall.setEnabled(self.is_admin)
        self.btn_mem_save.setEnabled(self.is_admin)

        # Balances
        self.cmb_bal_year.setEnabled(self.is_admin)
        self.list_bal_users.setEnabled(self.is_admin)
        self.spin_base_quota.setEnabled(self.is_admin)
        self.spin_carryover.setEnabled(self.is_admin)
        self.btn_bal_save.setEnabled(self.is_admin)

        # Users
        self.chk_show_inactive.setEnabled(self.is_admin)
        self.txt_new_user.setEnabled(self.is_admin)
        self.btn_add_user.setEnabled(self.is_admin)
        self.btn_deactivate.setEnabled(self.is_admin)
        self.btn_reactivate.setEnabled(self.is_admin)
        self.txt_rename.setEnabled(self.is_admin)
        self.btn_rename.setEnabled(self.is_admin)
        self.btn_hard_delete.setEnabled(self.is_admin)

        # Lock
        self.btn_refresh_lock.setEnabled(True)
        self.btn_unlock.setEnabled(self.is_admin)

    def _initial_load_all(self) -> None:
        # years default selection
        dy = get_default_year(self.db)
        if dy is None:
            dy = str(_today_year())
        try:
            dy_i = int(dy)
        except Exception:
            dy_i = _today_year()
        if dy_i < YEAR_MIN or dy_i > YEAR_MAX:
            dy_i = max(YEAR_MIN, min(YEAR_MAX, dy_i))

        # set combos
        self._set_combo_to_value(self.cmb_default_year, dy_i)
        self.lbl_current_default_year.setText(f"Jelenlegi alapértelmezett év: {dy_i}")

        self._set_combo_to_value(self.cmb_cal_year, dy_i)
        self._set_combo_to_value(self.cmb_mem_year, dy_i)
        self._set_combo_to_value(self.cmb_bal_year, dy_i)

        self.refresh_lock()
        self.reload_calendar_list()
        self.reload_membership_lists()
        self.reload_user_lists()
        self.reload_balances_list()

    @staticmethod
    def _set_combo_to_value(cmb: QComboBox, value: int) -> None:
        for i in range(cmb.count()):
            if cmb.itemData(i) == value:
                cmb.setCurrentIndex(i)
                return

    def _require_admin(self) -> bool:
        if not self.is_admin:
            QMessageBox.warning(self, "Nincs jogosultság", "Csak Admin használhatja ezt a funkciót.")
            return False
        return True

    # -------------------------
    # Tab: General
    # -------------------------

    def _build_general_tab(self) -> None:
        lay = QVBoxLayout(self._tab_general)

        gb = QGroupBox("Alapértelmezett év (ADMIN)")
        fl = QFormLayout(gb)

        self.cmb_default_year = QComboBox()
        for y in _years():
            self.cmb_default_year.addItem(str(y), y)

        row = QHBoxLayout()
        row.addWidget(self.cmb_default_year)

        self.btn_set_default_year = QPushButton("Legyen alapértelmezett év")
        self.btn_set_default_year.clicked.connect(self.on_set_default_year)
        row.addWidget(self.btn_set_default_year)

        fl.addRow("Év:", row)

        self.lbl_current_default_year = QLabel("Jelenlegi alapértelmezett év: -")
        fl.addRow("", self.lbl_current_default_year)

        lay.addWidget(gb)
        lay.addStretch(1)

    def on_set_default_year(self) -> None:
        if not self._require_admin():
            return
        year = int(self.cmb_default_year.currentData())
        set_default_year(self.db, year)
        audit(self.db, self.current_user["name"], "DEFAULT_YEAR_SET", str(year))
        self.lbl_current_default_year.setText(f"Jelenlegi alapértelmezett év: {year}")
        QMessageBox.information(self, "Kész", f"Alapértelmezett év beállítva: {year}")

    # -------------------------
    # Tab: Calendar
    # -------------------------

    def _build_calendar_tab(self) -> None:
        lay = QVBoxLayout(self._tab_calendar)

        top = QGroupBox("Naptárnapok (ünnepnapok + felülírások) (ADMIN)")
        top_l = QVBoxLayout(top)

        row1 = QHBoxLayout()
        self.cmb_cal_year = QComboBox()
        for y in _years():
            self.cmb_cal_year.addItem(str(y), y)
        self.cmb_cal_year.currentIndexChanged.connect(self.reload_calendar_list)
        row1.addWidget(QLabel("Év:"))
        row1.addWidget(self.cmb_cal_year, 0)

        self.btn_load_holidays = QPushButton("Ünnepnapok betöltése (fix + mozgó)")
        self.btn_load_holidays.clicked.connect(self.on_load_holidays)
        row1.addWidget(self.btn_load_holidays, 1)

        top_l.addLayout(row1)

        # Override editor
        row2 = QHBoxLayout()
        self.txt_override_date = QLineEdit()
        self.txt_override_date.setPlaceholderText("Dátum (YYYY-MM-DD)")
        self.txt_override_date.setFixedWidth(140)

        self.cmb_override_type = QComboBox()
        self.cmb_override_type.addItem("Munkanap (WORKDAY)", "WORKDAY")
        self.cmb_override_type.addItem("Pihenőnap/Ünnepnap (HOLIDAY)", "HOLIDAY")
        self.cmb_override_type.setFixedWidth(180)

        self.txt_override_note = QLineEdit()
        self.txt_override_note.setPlaceholderText("Megjegyzés (pl. áthelyezett munkanap)")

        self.btn_override_save = QPushButton("Felülírás mentése")
        self.btn_override_save.clicked.connect(self.on_override_save)

        self.btn_override_delete = QPushButton("Felülírás törlése (kijelölt dátum)")
        self.btn_override_delete.clicked.connect(self.on_override_delete)

        row2.addWidget(self.txt_override_date)
        row2.addWidget(self.cmb_override_type)
        row2.addWidget(self.txt_override_note, 1)
        row2.addWidget(self.btn_override_save)
        row2.addWidget(self.btn_override_delete)
        top_l.addLayout(row2)

        lay.addWidget(top)

        self.list_calendar = QListWidget()
        self.list_calendar.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_calendar.itemSelectionChanged.connect(self.on_calendar_select)
        lay.addWidget(self.list_calendar, 1)

    def on_load_holidays(self) -> None:
        if not self._require_admin():
            return
        year = int(self.cmb_cal_year.currentData())
        try:
            n = calendar_load_holidays_auto(self.db, year)
            audit(self.db, self.current_user["name"], "CAL_LOAD_HOLIDAYS", f"{year} ({n})")
            QMessageBox.information(self, "Kész", f"Ünnepnapok betöltve {year}-re. Módosítások: {n}")
            self.reload_calendar_list()
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Nem sikerült betölteni: {e}")

    def reload_calendar_list(self) -> None:
        self.list_calendar.clear()
        year = int(self.cmb_cal_year.currentData())

        try:
            rows = calendar_list_effective_days(self.db, year)
        except Exception as e:
            # don't crash settings UI
            QMessageBox.critical(self, "Program hiba", f"Naptár lekérdezési hiba:\n{e}")
            return

        for r in rows:
            # expected keys: date, day_type, name/note, source
            ymd = r.get("date", "")
            dt = _parse_ymd(ymd)
            if dt:
                wd = datetime.strptime(dt, "%Y-%m-%d").date().weekday()
                wd_map = ["H", "K", "Sze", "Cs", "P", "Szo", "V"]
                wd_txt = wd_map[wd]
            else:
                wd_txt = "?"

            day_type = r.get("day_type", "")
            src = r.get("source", "")  # AUTO / OVERRIDE / WEEKEND
            label = r.get("label", "") or r.get("name", "") or r.get("note", "")

            text = f"{ymd} ({wd_txt})  {day_type:7}  [{src}]  {label}".strip()
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, r)
            self.list_calendar.addItem(item)

    def on_calendar_select(self) -> None:
        item = self.list_calendar.currentItem()
        if not item:
            return
        r = item.data(Qt.UserRole) or {}
        ymd = r.get("date", "")
        self.txt_override_date.setText(ymd)

    def on_override_save(self) -> None:
        if not self._require_admin():
            return
        year = int(self.cmb_cal_year.currentData())
        ymd = _parse_ymd(self.txt_override_date.text())
        if not ymd:
            QMessageBox.warning(self, "Hiba", "Hibás dátum. Formátum: YYYY-MM-DD")
            return
        day_type = str(self.cmb_override_type.currentData())
        note = (self.txt_override_note.text() or "").strip()
        try:
            calendar_upsert_override(self.db, year, ymd, day_type, note)
            audit(self.db, self.current_user["name"], "CAL_OVERRIDE_UPSERT", f"{year} {ymd} {day_type} {note}")
            self.reload_calendar_list()
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Nem sikerült menteni: {e}")

    def on_override_delete(self) -> None:
        if not self._require_admin():
            return
        year = int(self.cmb_cal_year.currentData())
        ymd = _parse_ymd(self.txt_override_date.text())
        if not ymd:
            QMessageBox.warning(self, "Hiba", "Hibás dátum. Formátum: YYYY-MM-DD")
            return
        try:
            calendar_delete_override(self.db, year, ymd)
            audit(self.db, self.current_user["name"], "CAL_OVERRIDE_DELETE", f"{year} {ymd}")
            self.reload_calendar_list()
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Nem sikerült törölni: {e}")

    # -------------------------
    # Tab: Membership
    # -------------------------

    def _build_membership_tab(self) -> None:
        lay = QVBoxLayout(self._tab_membership)

        top = QGroupBox("Modulok beválasztása (ADMIN)")
        top_l = QVBoxLayout(top)

        row = QHBoxLayout()
        self.cmb_mem_year = QComboBox()
        for y in _years():
            self.cmb_mem_year.addItem(str(y), y)
        self.cmb_mem_year.currentIndexChanged.connect(self.reload_membership_lists)
        row.addWidget(QLabel("Év:"))
        row.addWidget(self.cmb_mem_year)
        row.addStretch(1)

        self.btn_mem_save = QPushButton("Mentés (modul résztvevők)")
        self.btn_mem_save.clicked.connect(self.on_membership_save)
        row.addWidget(self.btn_mem_save)
        top_l.addLayout(row)

        split = QSplitter(Qt.Horizontal)

        left = QGroupBox("Szabadság modul (LEAVE) résztvevők")
        ll = QVBoxLayout(left)
        self.list_mem_leave = QListWidget()
        self.list_mem_leave.setSelectionMode(QAbstractItemView.NoSelection)
        ll.addWidget(self.list_mem_leave)

        right = QGroupBox("Készenlét modul (ONCALL) résztvevők")
        rl = QVBoxLayout(right)
        self.list_mem_oncall = QListWidget()
        self.list_mem_oncall.setSelectionMode(QAbstractItemView.NoSelection)
        rl.addWidget(self.list_mem_oncall)

        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)

        top_l.addWidget(split, 1)

        lay.addWidget(top, 1)

    def reload_membership_lists(self) -> None:
        year = int(self.cmb_mem_year.currentData())
        self.list_mem_leave.clear()
        self.list_mem_oncall.clear()

        users = [u for u in list_users(self.db, include_inactive=False) if u["role"] == "USER" and int(u["active"]) == 1]
        mem = membership_get_year(self.db, year)
        leave_ids = set(mem.get("LEAVE", set()))
        oncall_ids = set(mem.get("ONCALL", set()))

        for u in users:
            it = QListWidgetItem(u["name"])
            it.setData(Qt.UserRole, u)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if u["id"] in leave_ids else Qt.Unchecked)
            self.list_mem_leave.addItem(it)

        for u in users:
            it = QListWidgetItem(u["name"])
            it.setData(Qt.UserRole, u)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if u["id"] in oncall_ids else Qt.Unchecked)
            self.list_mem_oncall.addItem(it)

    def on_membership_save(self) -> None:
        if not self._require_admin():
            return
        year = int(self.cmb_mem_year.currentData())

        leave_ids: set[int] = set()
        for i in range(self.list_mem_leave.count()):
            it = self.list_mem_leave.item(i)
            u = it.data(Qt.UserRole)
            if it.checkState() == Qt.Checked:
                leave_ids.add(int(u["id"]))

        oncall_ids: set[int] = set()
        for i in range(self.list_mem_oncall.count()):
            it = self.list_mem_oncall.item(i)
            u = it.data(Qt.UserRole)
            if it.checkState() == Qt.Checked:
                oncall_ids.add(int(u["id"]))

        try:
            membership_set_year(self.db, year, "LEAVE", leave_ids)
            membership_set_year(self.db, year, "ONCALL", oncall_ids)
            audit(self.db, self.current_user["name"], "MEMBERSHIP_SAVE", f"{year} leave={len(leave_ids)} oncall={len(oncall_ids)}")
            QMessageBox.information(self, "Kész", "Modul résztvevők elmentve.")
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Mentés sikertelen: {e}")

    # -------------------------
    # Tab: Leave balances
    # -------------------------

    def _build_balances_tab(self) -> None:
        lay = QVBoxLayout(self._tab_balances)

        gb = QGroupBox("Szabadság keretek (ADMIN)")
        gb_l = QVBoxLayout(gb)

        row = QHBoxLayout()
        self.cmb_bal_year = QComboBox()
        for y in _years():
            self.cmb_bal_year.addItem(str(y), y)
        self.cmb_bal_year.currentIndexChanged.connect(self.reload_balances_list)
        row.addWidget(QLabel("Év:"))
        row.addWidget(self.cmb_bal_year)
        row.addStretch(1)
        gb_l.addLayout(row)

        splitter = QSplitter(Qt.Horizontal)

        # Left: user list (BIG!)
        left = QWidget()
        left_l = QVBoxLayout(left)
        self.lbl_bal_selected = QLabel("Kijelölt: -")
        f = QFont()
        f.setBold(True)
        self.lbl_bal_selected.setFont(f)
        left_l.addWidget(self.lbl_bal_selected)

        self.list_bal_users = QListWidget()
        self.list_bal_users.setMinimumWidth(260)
        self.list_bal_users.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_bal_users.itemSelectionChanged.connect(self.on_balance_user_selected)
        left_l.addWidget(self.list_bal_users, 1)

        splitter.addWidget(left)

        # Right: editor
        right = QWidget()
        right_l = QVBoxLayout(right)

        form = QFormLayout()
        self.spin_base_quota = QDoubleSpinBox()
        self.spin_base_quota.setDecimals(2)
        self.spin_base_quota.setRange(0, 999)
        self.spin_base_quota.setSingleStep(1.0)

        self.spin_carryover = QDoubleSpinBox()
        self.spin_carryover.setDecimals(2)
        self.spin_carryover.setRange(0, 999)
        self.spin_carryover.setSingleStep(1.0)

        form.addRow("Keret (nap):", self.spin_base_quota)
        form.addRow("Áthozott (nap):", self.spin_carryover)
        right_l.addLayout(form)

        self.btn_bal_save = QPushButton("Keret mentése a kijelölt felhasználónak")
        self.btn_bal_save.clicked.connect(self.on_balance_save_clicked)
        right_l.addWidget(self.btn_bal_save)

        self.lbl_bal_hint = QLabel(
            "Tipp: kattints bal oldalt egy névre.\n"
            "A keret SZ+X jelölésekhez használható (később összesítőben)."
        )
        self.lbl_bal_hint.setStyleSheet("color: #666;")
        right_l.addWidget(self.lbl_bal_hint)

        right_l.addStretch(1)
        splitter.addWidget(right)

        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)

        gb_l.addWidget(splitter, 1)

        lay.addWidget(gb, 1)

        # cache
        self._balances_cache_by_user_id: dict[int, dict] = {}

    def reload_balances_list(self) -> None:
        self.list_bal_users.clear()
        self._balances_cache_by_user_id.clear()
        self.lbl_bal_selected.setText("Kijelölt: -")

        year = int(self.cmb_bal_year.currentData())

        # Only active USERs (admin not included)
        users = [u for u in list_users(self.db, include_inactive=False) if u["role"] == "USER" and int(u["active"]) == 1]

        # balances
        try:
            rows = get_leave_balances_for_year(self.db, year)
        except Exception as e:
            QMessageBox.critical(self, "Program hiba", f"Keret lekérdezési hiba:\n{e}")
            return

        for r in rows:
            self._balances_cache_by_user_id[int(r["user_id"])] = r

        for u in users:
            uid = int(u["id"])
            b = self._balances_cache_by_user_id.get(uid, {})
            base = float(b.get("base_quota_days", 0) or 0)
            carry = float(b.get("carryover_days", 0) or 0)
            text = f"{u['name']}  | Keret: {base:.2f}  Áthozott: {carry:.2f}"
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, u)
            self.list_bal_users.addItem(it)

        # preselect first
        if self.list_bal_users.count() > 0:
            self.list_bal_users.setCurrentRow(0)

    def on_balance_user_selected(self) -> None:
        it = self.list_bal_users.currentItem()
        if not it:
            self.lbl_bal_selected.setText("Kijelölt: -")
            return
        u = it.data(Qt.UserRole)
        name = u["name"]
        uid = int(u["id"])
        self.lbl_bal_selected.setText(f"Kijelölt: {name} (ID: {uid})")

        b = self._balances_cache_by_user_id.get(uid, {})
        self.spin_base_quota.setValue(float(b.get("base_quota_days", 0) or 0))
        self.spin_carryover.setValue(float(b.get("carryover_days", 0) or 0))

    def on_balance_save_clicked(self) -> None:
        if not self._require_admin():
            return

        it = self.list_bal_users.currentItem()
        if not it:
            QMessageBox.warning(self, "Figyelmeztetés", "Jelöld ki a felhasználót a bal oldali listában.")
            return

        u = it.data(Qt.UserRole)
        uid = int(u["id"])
        year = int(self.cmb_bal_year.currentData())

        base = float(self.spin_base_quota.value())
        carry = float(self.spin_carryover.value())

        try:
            upsert_leave_balance(self.db, year, uid, base, carry, actor_name=self.current_user["name"])
            audit(self.db, self.current_user["name"], "LEAVE_BALANCE_UPSERT", f"{year} user_id={uid} base={base} carry={carry}")
            QMessageBox.information(self, "Kész", "Keret elmentve.")
            self.reload_balances_list()
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Mentés sikertelen:\n{e}")

    # -------------------------
    # Tab: Users
    # -------------------------

    def _build_users_tab(self) -> None:
        lay = QVBoxLayout(self._tab_users)

        gb = QGroupBox("Felhasználók (ADMIN)")
        gb_l = QVBoxLayout(gb)

        row_top = QHBoxLayout()
        self.chk_show_inactive = QCheckBox("Deaktiváltak megjelenítése")
        self.chk_show_inactive.stateChanged.connect(self.reload_user_lists)
        row_top.addWidget(self.chk_show_inactive)
        row_top.addStretch(1)
        gb_l.addLayout(row_top)

        # Add user
        row_add = QHBoxLayout()
        self.txt_new_user = QLineEdit()
        self.txt_new_user.setPlaceholderText("Új felhasználó neve")
        self.btn_add_user = QPushButton("Hozzáadás")
        self.btn_add_user.clicked.connect(self.on_add_user)
        row_add.addWidget(self.txt_new_user, 1)
        row_add.addWidget(self.btn_add_user)
        gb_l.addLayout(row_add)

        # Big list
        self.list_users = QListWidget()
        self.list_users.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_users.itemSelectionChanged.connect(self.on_user_selected)
        self.list_users.setMinimumHeight(260)
        gb_l.addWidget(self.list_users, 1)

        # Actions row
        row_act = QHBoxLayout()
        self.btn_deactivate = QPushButton("Deaktiválás")
        self.btn_deactivate.clicked.connect(self.on_deactivate_user)
        self.btn_reactivate = QPushButton("Újraaktiválás")
        self.btn_reactivate.clicked.connect(self.on_reactivate_user)
        self.btn_hard_delete = QPushButton("Végleges törlés (csak ha nincs adat)")
        self.btn_hard_delete.clicked.connect(self.on_hard_delete_user)

        row_act.addWidget(self.btn_deactivate)
        row_act.addWidget(self.btn_reactivate)
        row_act.addWidget(self.btn_hard_delete)
        gb_l.addLayout(row_act)

        # Rename
        row_ren = QHBoxLayout()
        self.txt_rename = QLineEdit()
        self.txt_rename.setPlaceholderText("Kijelölt felhasználó új neve")
        self.btn_rename = QPushButton("Átnevezés")
        self.btn_rename.clicked.connect(self.on_rename_user)
        row_ren.addWidget(self.txt_rename, 1)
        row_ren.addWidget(self.btn_rename)
        gb_l.addLayout(row_ren)

        self.lbl_user_selected = QLabel("Kijelölt: -")
        self.lbl_user_selected.setStyleSheet("color: #666;")
        gb_l.addWidget(self.lbl_user_selected)

        lay.addWidget(gb, 1)

    def reload_user_lists(self) -> None:
        self.list_users.clear()
        include_inactive = self.chk_show_inactive.isChecked()
        users = list_users(self.db, include_inactive=include_inactive)

        # admin not shown/managed here as user
        users = [u for u in users if u["role"] == "USER"]

        for u in users:
            active = int(u["active"])
            txt = f"{u['name']}  ({'AKTÍV' if active else 'INAKTÍV'})"
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, u)
            self.list_users.addItem(it)

        if self.list_users.count() > 0:
            self.list_users.setCurrentRow(0)

    def on_user_selected(self) -> None:
        it = self.list_users.currentItem()
        if not it:
            self.lbl_user_selected.setText("Kijelölt: -")
            return
        u = it.data(Qt.UserRole)
        self.lbl_user_selected.setText(f"Kijelölt: {u['name']} (ID: {u['id']})")
        self.txt_rename.setText(u["name"])

    def on_add_user(self) -> None:
        if not self._require_admin():
            return
        name = (self.txt_new_user.text() or "").strip()
        if not name:
            return
        try:
            create_user(self.db, name)
            audit(self.db, self.current_user["name"], "USER_CREATE", name)
            self.txt_new_user.clear()
            self.reload_user_lists()
            # refresh membership/balances because list of users changed
            self.reload_membership_lists()
            self.reload_balances_list()
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Nem sikerült felvenni:\n{e}")

    def _current_selected_user(self) -> Optional[dict]:
        it = self.list_users.currentItem()
        if not it:
            return None
        return it.data(Qt.UserRole)

    def on_deactivate_user(self) -> None:
        if not self._require_admin():
            return
        u = self._current_selected_user()
        if not u:
            QMessageBox.warning(self, "Figyelmeztetés", "Jelöld ki a felhasználót.")
            return
        deactivate_user(self.db, int(u["id"]))
        audit(self.db, self.current_user["name"], "USER_DEACTIVATE", u["name"])
        self.reload_user_lists()
        self.reload_membership_lists()
        self.reload_balances_list()

    def on_reactivate_user(self) -> None:
        if not self._require_admin():
            return
        u = self._current_selected_user()
        if not u:
            QMessageBox.warning(self, "Figyelmeztetés", "Jelöld ki a felhasználót.")
            return
        reactivate_user(self.db, int(u["id"]))
        audit(self.db, self.current_user["name"], "USER_REACTIVATE", u["name"])
        self.reload_user_lists()
        self.reload_membership_lists()
        self.reload_balances_list()

    def on_rename_user(self) -> None:
        if not self._require_admin():
            return
        u = self._current_selected_user()
        if not u:
            QMessageBox.warning(self, "Figyelmeztetés", "Jelöld ki a felhasználót.")
            return
        new_name = (self.txt_rename.text() or "").strip()
        if not new_name:
            QMessageBox.warning(self, "Hiba", "Az új név nem lehet üres.")
            return
        try:
            rename_user(self.db, int(u["id"]), new_name)
            audit(self.db, self.current_user["name"], "USER_RENAME", f"{u['name']} -> {new_name}")
            self.reload_user_lists()
            self.reload_membership_lists()
            self.reload_balances_list()
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Átnevezés sikertelen:\n{e}")

    def on_hard_delete_user(self) -> None:
        if not self._require_admin():
            return
        u = self._current_selected_user()
        if not u:
            QMessageBox.warning(self, "Figyelmeztetés", "Jelöld ki a felhasználót.")
            return

        name = u["name"]
        uid = int(u["id"])

        resp = QMessageBox.question(
            self,
            "Végleges törlés",
            f"Biztosan végleg törlöd?\n\nNév: {name}\nID: {uid}\n\n"
            "Csak akkor engedélyezett, ha nincs hozzá szabadság adat / log.\n"
            "A modul-beválasztásokat a rendszer törli.",
        )
        if resp != QMessageBox.Yes:
            return

        ok, reason = hard_delete_user_if_allowed(self.db, uid)
        if ok:
            audit(self.db, self.current_user["name"], "USER_HARD_DELETE", f"{name} ({uid})")
            QMessageBox.information(self, "Kész", "Felhasználó törölve.")
            self.reload_user_lists()
            self.reload_membership_lists()
            self.reload_balances_list()
        else:
            QMessageBox.warning(self, "Nem törölhető", reason)

    # -------------------------
    # Tab: Lock
    # -------------------------

    def _build_lock_tab(self) -> None:
        lay = QVBoxLayout(self._tab_lock)

        gb = QGroupBox("Zárolás (5 perc inaktivitás)")
        gb_l = QVBoxLayout(gb)

        self.lbl_lock = QLabel("—")
        gb_l.addWidget(self.lbl_lock)

        row = QHBoxLayout()
        self.btn_refresh_lock = QPushButton("Zárolás állapot frissítése")
        self.btn_refresh_lock.clicked.connect(self.refresh_lock)
        row.addWidget(self.btn_refresh_lock)

        self.btn_unlock = QPushButton("Zárolás feloldása (ADMIN)")
        self.btn_unlock.clicked.connect(self.unlock)
        row.addWidget(self.btn_unlock)

        row.addStretch(1)
        gb_l.addLayout(row)

        lay.addWidget(gb)
        lay.addStretch(1)

    def refresh_lock(self) -> None:
        st = get_lock_state(self.db)
        if st.is_locked() and not st.is_expired():
            self.lbl_lock.setText(f"Zárolva: {st.locked_by_name}")
        elif st.is_locked() and st.is_expired():
            self.lbl_lock.setText(f"Zárolás lejárt (5 perc): {st.locked_by_name}")
        else:
            self.lbl_lock.setText("Nincs zárolás.")

    def unlock(self) -> None:
        if not self._require_admin():
            return
        force_release_lock(self.db, actor_name=self.current_user["name"], reason="Admin feloldás (Beállítások)")
        audit(self.db, self.current_user["name"], "UNLOCK", "Admin feloldotta a zárolást")
        QMessageBox.information(self, "Kész", "Zárolás feloldva.")
        self.refresh_lock()