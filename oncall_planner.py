from __future__ import annotations

import calendar
import datetime as dt

from PySide6.QtCore import Qt, QRect, QSignalBlocker
from PySide6.QtGui import QColor, QBrush, QFont, QPainter
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QMessageBox, QTableWidget, QTableWidgetItem, QAbstractItemView,
    QScrollArea, QFrame, QStyledItemDelegate, QStyleOptionViewItem, QStyle,
    QTabWidget, QCheckBox, QGroupBox, QListWidget, QListWidgetItem,
    QFormLayout, QSpinBox, QLineEdit, QDateEdit, QGridLayout, QSplitter
)

from app.db import Database
from app.repo import (
    get_default_year, is_user_in_module,
    list_oncall_eligible_users_sorted_by_team,
    list_oncall_marks_for_month, save_oncall_mark,
    get_day_type,
    is_saturday, is_sunday,
    get_oncall_minutes_year_by_month_for_users,
    get_oncall_minutes_month_for_users,
    get_oncall_minutes_year_total_for_users,
    format_minutes_hhmm,
    # exclusions highlight
    get_oncall_excluded_days_for_month,
    # employee profile + exclusions CRUD
    get_employee_profile, upsert_employee_profile,
    list_employee_excl_ranges, add_employee_excl_range, delete_employee_excl_range,
    list_employee_excl_weeks, set_employee_excl_weeks,
    copy_employee_profiles_year,
)

TEAM_COLORS_QCOLOR = {
    "green": QColor("#36b24a"),
    "yellow": QColor("#d3a600"),
    "red": QColor("#d64545"),
    "blue": QColor("#2f6fed"),
    "gray": QColor("#6e6e6e"),
}
TEAM_COLORS_FILL = {
    "green": QColor("#b7f7c1"),
    "yellow": QColor("#fff2a8"),
    "red": QColor("#ffb3b3"),
    "blue": QColor("#b7d7ff"),
    "gray": QColor("#e0e0e0"),
}

# Day background rules
BG_SUN_HOL = QColor("#ffd7d7")   # pale red
BG_SAT = QColor("#dff5df")       # pale green
BG_WORK = QColor("#ffffff")      # white

# Exclusion overlay (diagonal hatch)
EXCL_OVERLAY = QColor(0, 0, 0, 55)  # semi-transparent black

NAME_COL_W = 190
DAY_COL_W = 22
HEADER_FONT_PT = 8
CELL_FONT_PT = 8
HEADER_HEIGHT = 34
ROW_HEIGHT = 20

MONTH_LIMIT_MINUTES = 168 * 60

HU_MONTH_SHORT = {
    1: "jan", 2: "feb", 3: "márc", 4: "ápr", 5: "máj", 6: "jún",
    7: "júl", 8: "aug", 9: "szept", 10: "okt", 11: "nov", 12: "dec",
}


def _iso_week_date_range_label(year: int, week_no: int) -> str:
    """
    ISO-week label for UI:
      'YYYY-MM-DD .. YYYY-MM-DD'
    Uses ISO year/week rules (week 1 can start in previous calendar year).
    We still store "year" as planning-year in DB; week numbers match highlighting logic.
    """
    try:
        mon = dt.date.fromisocalendar(int(year), int(week_no), 1)
        sun = dt.date.fromisocalendar(int(year), int(week_no), 7)
        return f"{mon.isoformat()} .. {sun.isoformat()}"
    except Exception:
        return ""


class OnCallCellDelegate(QStyledItemDelegate):
    """
    Paints standby marks without text:
      - FULL: full cell fill with team color
      - START: right half fill
      - END: left half fill
    Also paints exclusion overlay (diagonal hatch) if excluded.
    """
    def __init__(self, get_team_for_row, get_mark_for_cell, get_day_bg_for_cell, is_excluded_for_cell, parent=None):
        super().__init__(parent)
        self.get_team_for_row = get_team_for_row
        self.get_mark_for_cell = get_mark_for_cell
        self.get_day_bg_for_cell = get_day_bg_for_cell
        self.is_excluded_for_cell = is_excluded_for_cell

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        painter.save()
        style = opt.widget.style() if opt.widget else None
        if style:
            style.drawPrimitive(QStyle.PE_PanelItemViewItem, opt, painter, opt.widget)

        rect: QRect = opt.rect

        # base background (work/sat/sun/holiday)
        bg = self.get_day_bg_for_cell(index.row(), index.column())
        if bg is not None:
            painter.fillRect(rect, QBrush(bg))

        # exclusion overlay (diagonal hatch)
        try:
            if self.is_excluded_for_cell(index.row(), index.column()):
                painter.fillRect(rect, QBrush(EXCL_OVERLAY, Qt.BDiagPattern))
        except Exception:
            pass

        # oncall mark overlay
        mark = self.get_mark_for_cell(index.row(), index.column())
        if mark:
            team = self.get_team_for_row(index.row())
            fill = TEAM_COLORS_FILL.get(team, TEAM_COLORS_FILL["gray"])

            if mark == "FULL":
                painter.fillRect(rect, QBrush(fill))
            elif mark == "START":
                half = QRect(rect.x() + rect.width() // 2, rect.y(), rect.width() - rect.width() // 2, rect.height())
                painter.fillRect(half, QBrush(fill))
            elif mark == "END":
                half = QRect(rect.x(), rect.y(), rect.width() // 2, rect.height())
                painter.fillRect(half, QBrush(fill))

            border = TEAM_COLORS_QCOLOR.get(team, TEAM_COLORS_QCOLOR["gray"])
            painter.setPen(border)
            painter.drawRect(rect.adjusted(0, 0, -1, -1))

        if opt.state & QStyle.State_Selected and style:
            style.drawPrimitive(QStyle.PE_FrameFocusRect, opt, painter, opt.widget)

        painter.restore()

    def displayText(self, value, locale):
        return ""


class MonthBlock(QFrame):
    """
    Month grid with all eligible users.
    Drag selection works, applies START/FULL/END per contiguous range.
    Highlights excluded days with diagonal hatch.
    """
    def __init__(self, db: Database, planner: "OnCallPlanner", year: int, month: int):
        super().__init__()
        self.db = db
        self.planner = planner
        self.year = year
        self.month = month

        self.setFrameShape(QFrame.StyledPanel)

        self._users: list[dict] = []
        self._marks: dict[tuple[int, str], str] = {}
        self._excluded: set[tuple[int, str]] = set()

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        lay.addLayout(top)

        self.lbl = QLabel(f"{year:04d}-{month:02d}  ({HU_MONTH_SHORT.get(month,'')})")
        f = self.lbl.font()
        f.setBold(True)
        self.lbl.setFont(f)
        top.addWidget(self.lbl)
        top.addStretch(1)

        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.cellClicked.connect(self._cell_clicked)
        lay.addWidget(self.table)

        self._delegate: OnCallCellDelegate | None = None
        self.refresh()

    def refresh(self) -> None:
        self._users = self.planner.all_users_sorted()
        self._marks = list_oncall_marks_for_month(self.db, self.year, self.month)

        user_ids = [int(u["id"]) for u in self._users]
        self._excluded = get_oncall_excluded_days_for_month(self.db, self.year, self.month, user_ids)

        days_in_month = calendar.monthrange(self.year, self.month)[1]
        cols = 1 + days_in_month
        rows = len(self._users)

        self.table.clear()
        self.table.setRowCount(rows)
        self.table.setColumnCount(cols)

        self.table.setFont(QFont(self.table.font().family(), CELL_FONT_PT))
        self.table.horizontalHeader().setFont(QFont(self.table.font().family(), HEADER_FONT_PT))
        self.table.horizontalHeader().setFixedHeight(HEADER_HEIGHT)

        self.table.setHorizontalHeaderItem(0, QTableWidgetItem("Név"))
        self.table.setColumnWidth(0, NAME_COL_W)

        wd_map = ["H", "K", "Sz", "Cs", "P", "Szo", "V"]
        for dday in range(1, days_in_month + 1):
            wd = dt.date(self.year, self.month, dday).weekday()
            it = QTableWidgetItem(f"{dday:02d}\n{wd_map[wd]}")
            it.setTextAlignment(Qt.AlignCenter)
            self.table.setHorizontalHeaderItem(dday, it)
            self.table.setColumnWidth(dday, DAY_COL_W)

        for r, u in enumerate(self._users):
            self.table.setRowHeight(r, ROW_HEIGHT)
            name_item = QTableWidgetItem(u["name"])
            name_item.setFlags(name_item.flags() ^ Qt.ItemIsEditable)
            self.table.setItem(r, 0, name_item)
            for c in range(1, cols):
                self.table.setItem(r, c, QTableWidgetItem(""))

        # 168h warning: mark names red if exceeded
        mins_by_user = get_oncall_minutes_month_for_users(self.db, self.year, self.month, user_ids)
        for r, u in enumerate(self._users):
            uid = int(u["id"])
            if mins_by_user.get(uid, 0) > MONTH_LIMIT_MINUTES:
                self.table.item(r, 0).setBackground(QBrush(QColor("#ff9c9c")))

        def team_for_row(row: int) -> str:
            if row < 0 or row >= len(self._users):
                return "gray"
            return str(self._users[row].get("team_color") or "gray")

        def mark_for_cell(row: int, col: int) -> str | None:
            if col <= 0 or row < 0 or row >= len(self._users):
                return None
            uid = int(self._users[row]["id"])
            iso = dt.date(self.year, self.month, col).isoformat()
            mt = (self._marks.get((uid, iso), "") or "").strip().upper()
            return mt if mt in ("START", "FULL", "END") else None

        def day_bg_for_cell(_row: int, col: int) -> QColor | None:
            if col <= 0:
                return None
            iso = dt.date(self.year, self.month, col).isoformat()

            if get_day_type(self.db, self.year, iso) == "HOLIDAY" or is_sunday(self.db, self.year, iso):
                return BG_SUN_HOL

            if is_saturday(self.db, self.year, iso) and get_day_type(self.db, self.year, iso) != "WORKDAY":
                return BG_SAT

            return BG_WORK

        def is_excluded_for_cell(row: int, col: int) -> bool:
            if col <= 0 or row < 0 or row >= len(self._users):
                return False
            uid = int(self._users[row]["id"])
            iso = dt.date(self.year, self.month, col).isoformat()
            return (uid, iso) in self._excluded

        self._delegate = OnCallCellDelegate(team_for_row, mark_for_cell, day_bg_for_cell, is_excluded_for_cell, parent=self.table)
        for c in range(1, cols):
            self.table.setItemDelegateForColumn(c, self._delegate)
        self.table.viewport().update()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._apply_drag_selection_if_any()

    def _apply_drag_selection_if_any(self) -> None:
        idxs = self.table.selectedIndexes()
        if not idxs:
            return

        by_row: dict[int, list[int]] = {}
        for idx in idxs:
            r = idx.row()
            c = idx.column()
            if c <= 0:
                continue
            by_row.setdefault(r, []).append(c)
        if not by_row:
            return

        any_saved = False
        for r, cols in by_row.items():
            if r < 0 or r >= len(self._users):
                continue
            uid = int(self._users[r]["id"])
            cols = sorted(set(cols))

            ranges: list[list[int]] = []
            cur: list[int] = []
            prev = None
            for c in cols:
                if prev is None or c == prev + 1:
                    cur.append(c)
                else:
                    ranges.append(cur)
                    cur = [c]
                prev = c
            if cur:
                ranges.append(cur)

            for rg in ranges:
                if len(rg) == 1:
                    iso = dt.date(self.year, self.month, rg[0]).isoformat()
                    save_oncall_mark(self.db, self.year, uid, iso, "FULL", self.planner.current_user["name"])
                    any_saved = True
                    continue

                iso0 = dt.date(self.year, self.month, rg[0]).isoformat()
                save_oncall_mark(self.db, self.year, uid, iso0, "START", self.planner.current_user["name"])
                for c in rg[1:-1]:
                    iso = dt.date(self.year, self.month, c).isoformat()
                    save_oncall_mark(self.db, self.year, uid, iso, "FULL", self.planner.current_user["name"])
                isoN = dt.date(self.year, self.month, rg[-1]).isoformat()
                save_oncall_mark(self.db, self.year, uid, isoN, "END", self.planner.current_user["name"])
                any_saved = True

        if any_saved:
            self.table.clearSelection()
            self._marks = list_oncall_marks_for_month(self.db, self.year, self.month)
            self.refresh()  # refresh local month block (includes exclusion highlight)
            self.planner.refresh_all()

    def _cell_clicked(self, row: int, col: int) -> None:
        if col <= 0 or row < 0 or row >= len(self._users):
            return
        uid = int(self._users[row]["id"])
        iso = dt.date(self.year, self.month, col).isoformat()

        old = (self._marks.get((uid, iso), "") or "").strip().upper()
        cycle = ["", "START", "FULL", "END"]
        try:
            nxt = cycle[(cycle.index(old) + 1) % len(cycle)]
        except ValueError:
            nxt = ""

        save_oncall_mark(self.db, self.year, uid, iso, nxt, self.planner.current_user["name"])
        self._marks[(uid, iso)] = nxt
        self.planner.refresh_all()


class OnCallPlanner(QWidget):
    def __init__(self, db: Database, current_user: dict):
        super().__init__()
        self.db = db
        self.current_user = current_user
        self.setWindowTitle("Készenlét tervező")

        self.year = get_default_year(self.db)
        self._users_cache: list[dict] | None = None

        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        root.addLayout(bar)
        bar.addWidget(QLabel("Év:"))
        self.cmb_year = QComboBox()
        for y in range(2020, 2041):
            self.cmb_year.addItem(str(y), y)
        self.cmb_year.setCurrentText(str(self.year))
        self.cmb_year.currentIndexChanged.connect(self._year_changed)
        bar.addWidget(self.cmb_year)

        self.btn_copy_prev = QPushButton("Másolás előző évből")
        self.btn_copy_prev.clicked.connect(self._copy_prev_year)
        bar.addWidget(self.btn_copy_prev)

        bar.addStretch(1)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self.tab_plan = QWidget()
        self.tabs.addTab(self.tab_plan, "Tervezés")

        self.tab_employees = QWidget()
        self.tabs.addTab(self.tab_employees, "Munkatársak")

        self._build_plan_tab()
        self._build_employees_tab()

        self._apply_permissions()
        self.refresh_all()

    def _apply_permissions(self) -> None:
        if self.current_user["role"] == "ADMIN":
            self.setEnabled(False)
            QMessageBox.information(self, "Info", "Admin nem szerkeszti a Készenlét modult.")
            return
        uid = int(self.current_user["id"])
        y = int(self.cmb_year.currentData())
        allowed = is_user_in_module(self.db, y, "ONCALL", uid)
        self.setEnabled(allowed)
        if not allowed:
            QMessageBox.warning(
                self,
                "Nincs jogosultság",
                "Ehhez az évhez nincs ONCALL jogosultságod (Beállítások → Modulok beválasztása).",
            )

    def _build_plan_tab(self) -> None:
        lay = QVBoxLayout(self.tab_plan)

        legend = QLabel(
            "Jelmagyarázat: START=jobb fél, FULL=teljes, END=bal fél. "
            "Háttér: Ünnepnap+vasárnap halvány piros, szombat halvány zöld (ha nem munkanap), munkanap fehér. "
            "168 óra/hó felett a név piros. "
            "Kizárt nap: átlós csíkozás."
        )
        legend.setWordWrap(True)
        lay.addWidget(legend)

        mrow = QHBoxLayout()
        lay.addLayout(mrow)
        mrow.addWidget(QLabel("Megjelenítendő hónapok:"))
        self.month_checks: list[QCheckBox] = []
        for m in range(1, 13):
            cb = QCheckBox(f"{m}")
            cb.setChecked(m in (1, 2, 3))
            cb.stateChanged.connect(self.refresh_all)
            self.month_checks.append(cb)
            mrow.addWidget(cb)
        mrow.addStretch(1)

        self.grp_summary = QGroupBox("Összesítő (év + hónapok)")
        lay.addWidget(self.grp_summary)
        sumlay = QVBoxLayout(self.grp_summary)

        self.tbl_summary = QTableWidget()
        self.tbl_summary.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_summary.setColumnCount(15)
        self.tbl_summary.setHorizontalHeaderLabels(["Név", "Csapat", "Éves össz"] + [f"{m:02d}" for m in range(1, 13)])
        self.tbl_summary.setColumnWidth(0, 220)
        self.tbl_summary.setColumnWidth(1, 70)
        self.tbl_summary.setColumnWidth(2, 80)
        for i in range(12):
            self.tbl_summary.setColumnWidth(3 + i, 55)
        sumlay.addWidget(self.tbl_summary)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        lay.addWidget(self.scroll, 1)

        self.months_container = QWidget()
        self.months_layout = QVBoxLayout(self.months_container)
        self.months_layout.setContentsMargins(0, 0, 0, 0)
        self.months_layout.setSpacing(8)
        self.scroll.setWidget(self.months_container)

    def _build_employees_tab(self) -> None:
        root = QHBoxLayout(self.tab_employees)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # Left: user list
        left = QWidget()
        left_lay = QVBoxLayout(left)

        left_lay.addWidget(QLabel("ONCALL munkatársak:"))
        self.lst_users = QListWidget()
        self.lst_users.currentItemChanged.connect(self._employees_user_changed)
        left_lay.addWidget(self.lst_users, 1)

        splitter.addWidget(left)

        # Right: details
        right = QWidget()
        right_lay = QVBoxLayout(right)

        # Profile box (kept minimal, still useful)
        self.grp_profile = QGroupBox("Profil (évhez kötött)")
        pf = QFormLayout(self.grp_profile)

        self.cmb_team = QComboBox()
        for k in ("green", "yellow", "red", "blue", "gray"):
            self.cmb_team.addItem(k, k)
        pf.addRow("Csapat szín:", self.cmb_team)

        self.cmb_shift = QComboBox()
        for k in ("H_H", "H_P", "P_H", "H_P_H"):
            self.cmb_shift.addItem(k, k)
        pf.addRow("Beosztás típus:", self.cmb_shift)

        self.spin_rot = QSpinBox()
        self.spin_rot.setRange(0, 50)
        pf.addRow("Rotáció (heti):", self.spin_rot)

        self.ed_note = QLineEdit()
        pf.addRow("Megjegyzés:", self.ed_note)

        btnrow = QHBoxLayout()
        self.btn_profile_save = QPushButton("Profil mentése")
        self.btn_profile_save.clicked.connect(self._employees_save_profile)
        btnrow.addWidget(self.btn_profile_save)
        btnrow.addStretch(1)
        pf.addRow(btnrow)

        right_lay.addWidget(self.grp_profile)

        # Exclusions: ranges
        self.grp_ranges = QGroupBox("Kizárás időszakra (naptól–napig)")
        rlay = QVBoxLayout(self.grp_ranges)

        self.tbl_ranges = QTableWidget()
        self.tbl_ranges.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_ranges.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_ranges.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_ranges.setColumnCount(4)
        self.tbl_ranges.setHorizontalHeaderLabels(["ID", "Kezdőnap", "Végnap", "Megjegyzés"])
        self.tbl_ranges.setColumnWidth(0, 60)
        self.tbl_ranges.setColumnWidth(1, 110)
        self.tbl_ranges.setColumnWidth(2, 110)
        self.tbl_ranges.setColumnWidth(3, 260)
        rlay.addWidget(self.tbl_ranges)

        addrow = QHBoxLayout()
        self.dt_from = QDateEdit()
        self.dt_from.setCalendarPopup(True)
        self.dt_to = QDateEdit()
        self.dt_to.setCalendarPopup(True)
        self.ed_range_note = QLineEdit()
        self.ed_range_note.setPlaceholderText("Megjegyzés (opcionális)")
        self.btn_add_range = QPushButton("Hozzáadás")
        self.btn_add_range.clicked.connect(self._employees_add_range)
        self.btn_del_range = QPushButton("Kijelölt törlése")
        self.btn_del_range.clicked.connect(self._employees_delete_range)

        addrow.addWidget(QLabel("Kezdő:"))
        addrow.addWidget(self.dt_from)
        addrow.addWidget(QLabel("Vég:"))
        addrow.addWidget(self.dt_to)
        addrow.addWidget(self.ed_range_note, 1)
        addrow.addWidget(self.btn_add_range)
        addrow.addWidget(self.btn_del_range)
        rlay.addLayout(addrow)

        right_lay.addWidget(self.grp_ranges)

        # Exclusions: weeks
        self.grp_weeks = QGroupBox("Kizárás egész hétre (1–53)")
        wlay = QVBoxLayout(self.grp_weeks)

        info = QLabel("Jelöld be a kizárt heteket. A hét mellett látszik a hét dátumtartománya.")
        info.setWordWrap(True)
        wlay.addWidget(info)

        grid = QGridLayout()
        self.week_checks: dict[int, QCheckBox] = {}
        col_count = 3
        row = 0
        col = 0
        for w in range(1, 54):
            cb = QCheckBox(f"{w:02d}  ({_iso_week_date_range_label(self.year, w)})")
            cb.stateChanged.connect(self._employees_weeks_changed)
            self.week_checks[w] = cb
            grid.addWidget(cb, row, col)
            col += 1
            if col >= col_count:
                col = 0
                row += 1
        wlay.addLayout(grid)

        right_lay.addWidget(self.grp_weeks, 1)

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)

    def _selected_months(self) -> list[int]:
        return [i + 1 for i, cb in enumerate(self.month_checks) if cb.isChecked()]

    def all_users_sorted(self) -> list[dict]:
        if self._users_cache is None:
            self._users_cache = list_oncall_eligible_users_sorted_by_team(self.db, self.year)
        return self._users_cache

    def _get_selected_employee_user_id(self) -> int | None:
        it = self.lst_users.currentItem()
        if not it:
            return None
        uid = it.data(Qt.UserRole)
        try:
            return int(uid)
        except Exception:
            return None

    def _year_changed(self) -> None:
        self.year = int(self.cmb_year.currentData())
        self._users_cache = None
        self._apply_permissions()
        self.refresh_all()

    def _copy_prev_year(self) -> None:
        y = int(self.cmb_year.currentData())
        from_y = y - 1
        users = self.all_users_sorted()
        only_ids = {int(u["id"]) for u in users}
        if not only_ids:
            QMessageBox.information(self, "Info", "Nincs ONCALL munkatárs ebben az évben.")
            return

        ret = QMessageBox.question(
            self,
            "Másolás",
            f"Biztosan átmásolod a {from_y} → {y} munkatárs profilokat?\n"
            "Ez NEM törli a meglévőket, csak felülírja az azonos user év párokat.",
        )
        if ret != QMessageBox.Yes:
            return

        n = copy_employee_profiles_year(
            self.db,
            from_year=from_y,
            to_year=y,
            only_user_ids=only_ids,
            actor_name=self.current_user.get("name", ""),
        )
        QMessageBox.information(self, "Kész", f"Átmásolva: {n} profil.")
        self._users_cache = None
        self.refresh_all()

    def _refresh_summary(self) -> None:
        users = self.all_users_sorted()
        user_ids = [int(u["id"]) for u in users]
        names = {int(u["id"]): u["name"] for u in users}
        team = {int(u["id"]): u.get("team_color", "gray") for u in users}

        by_month = get_oncall_minutes_year_by_month_for_users(self.db, self.year, user_ids)
        year_total = get_oncall_minutes_year_total_for_users(self.db, self.year, user_ids)

        self.tbl_summary.setRowCount(len(user_ids))
        for r, u in enumerate(users):
            uid = int(u["id"])
            it_name = QTableWidgetItem(names[uid])
            it_team = QTableWidgetItem(team[uid])
            it_team.setBackground(QBrush(TEAM_COLORS_FILL.get(team[uid], TEAM_COLORS_FILL["gray"])))

            it_year = QTableWidgetItem(format_minutes_hhmm(year_total.get(uid, 0)))

            self.tbl_summary.setItem(r, 0, it_name)
            self.tbl_summary.setItem(r, 1, it_team)
            self.tbl_summary.setItem(r, 2, it_year)

            for m in range(1, 13):
                mins = int(by_month.get((uid, m), 0))
                it = QTableWidgetItem(format_minutes_hhmm(mins))
                self.tbl_summary.setItem(r, 2 + m, it)

            over = any(int(by_month.get((uid, m), 0)) > MONTH_LIMIT_MINUTES for m in range(1, 13))
            if over:
                it_name.setBackground(QBrush(QColor("#ff9c9c")))

        self.tbl_summary.resizeRows_toContents = getattr(self.tbl_summary, "resizeRowsToContents", None)
        if callable(self.tbl_summary.resizeRows_toContents):
            self.tbl_summary.resizeRowsToContents()

    def _employees_refresh_user_list(self) -> None:
        self.lst_users.blockSignals(True)
        try:
            self.lst_users.clear()
            users = self.all_users_sorted()
            for u in users:
                it = QListWidgetItem(u["name"])
                it.setData(Qt.UserRole, int(u["id"]))
                # color hint on list
                tc = str(u.get("team_color") or "gray")
                it.setBackground(QBrush(TEAM_COLORS_FILL.get(tc, TEAM_COLORS_FILL["gray"])))
                self.lst_users.addItem(it)
        finally:
            self.lst_users.blockSignals(False)

        if self.lst_users.count() > 0 and self.lst_users.currentRow() < 0:
            self.lst_users.setCurrentRow(0)

    def _employees_user_changed(self, _cur: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        self._employees_load_selected_user()

    def _employees_load_selected_user(self) -> None:
        uid = self._get_selected_employee_user_id()
        if uid is None:
            return

        y = int(self.cmb_year.currentData())

        # profile
        prof = get_employee_profile(self.db, y, uid)
        with QSignalBlocker(self.cmb_team):
            self.cmb_team.setCurrentIndex(max(0, self.cmb_team.findData(prof.get("team_color", "gray"))))
        with QSignalBlocker(self.cmb_shift):
            self.cmb_shift.setCurrentIndex(max(0, self.cmb_shift.findData(prof.get("shift_type", "H_H"))))
        with QSignalBlocker(self.spin_rot):
            self.spin_rot.setValue(int(prof.get("rotation_weeks", 0) or 0))
        with QSignalBlocker(self.ed_note):
            self.ed_note.setText(str(prof.get("note", "") or ""))

        # ranges list
        self._employees_refresh_ranges()

        # weeks checkboxes
        weeks = set(list_employee_excl_weeks(self.db, y, uid))
        blocker = []
        try:
            for w, cb in self.week_checks.items():
                blocker.append(QSignalBlocker(cb))
                cb.setChecked(w in weeks)
                cb.setText(f"{w:02d}  ({_iso_week_date_range_label(y, w)})")
                cb.setToolTip(_iso_week_date_range_label(y, w))
        finally:
            blocker.clear()

        # set default dates for adding
        self.dt_from.setDate(dt.date(y, 1, 1))
        self.dt_to.setDate(dt.date(y, 1, 1))

    def _employees_refresh_ranges(self) -> None:
        uid = self._get_selected_employee_user_id()
        if uid is None:
            return
        y = int(self.cmb_year.currentData())

        rows = list_employee_excl_ranges(self.db, y, uid)
        self.tbl_ranges.setRowCount(len(rows))
        for r, rec in enumerate(rows):
            self.tbl_ranges.setItem(r, 0, QTableWidgetItem(str(rec.get("id", ""))))
            self.tbl_ranges.setItem(r, 1, QTableWidgetItem(str(rec.get("date_from", ""))))
            self.tbl_ranges.setItem(r, 2, QTableWidgetItem(str(rec.get("date_to", ""))))
            self.tbl_ranges.setItem(r, 3, QTableWidgetItem(str(rec.get("note", ""))))
        self.tbl_ranges.resizeRowsToContents()

    def _employees_save_profile(self) -> None:
        uid = self._get_selected_employee_user_id()
        if uid is None:
            return
        y = int(self.cmb_year.currentData())

        team = self.cmb_team.currentData()
        shift = self.cmb_shift.currentData()
        rot = int(self.spin_rot.value())
        note = self.ed_note.text()

        upsert_employee_profile(
            self.db, y, uid,
            team_color=str(team),
            shift_type=str(shift),
            rotation_weeks=rot,
            note=note,
            actor_name=self.current_user.get("name", ""),
        )
        # refresh team colors everywhere
        self._users_cache = None
        self._employees_refresh_user_list()
        self.refresh_all()

    def _employees_add_range(self) -> None:
        uid = self._get_selected_employee_user_id()
        if uid is None:
            return
        y = int(self.cmb_year.currentData())

        d1 = self.dt_from.date().toPython()
        d2 = self.dt_to.date().toPython()
        if d2 < d1:
            QMessageBox.warning(self, "Hiba", "A végdátum nem lehet korábbi, mint a kezdődátum.")
            return

        # optional: keep within year
        if d1.year != y or d2.year != y:
            QMessageBox.warning(self, "Hiba", "A kizárás dátumai az adott évben legyenek.")
            return

        add_employee_excl_range(
            self.db, y, uid,
            start_date=d1.isoformat(),
            end_date=d2.isoformat(),
            note=self.ed_range_note.text().strip(),
            actor_name=self.current_user.get("name", ""),
        )
        self.ed_range_note.clear()
        self._employees_refresh_ranges()
        self.refresh_all()

    def _employees_delete_range(self) -> None:
        row = self.tbl_ranges.currentRow()
        if row < 0:
            return
        it = self.tbl_ranges.item(row, 0)
        if not it:
            return
        try:
            excl_id = int(it.text())
        except Exception:
            return

        ret = QMessageBox.question(self, "Törlés", f"Biztosan törlöd a kizárást? (ID: {excl_id})")
        if ret != QMessageBox.Yes:
            return

        delete_employee_excl_range(self.db, excl_id, actor_name=self.current_user.get("name", ""))
        self._employees_refresh_ranges()
        self.refresh_all()

    def _employees_weeks_changed(self) -> None:
        uid = self._get_selected_employee_user_id()
        if uid is None:
            return
        y = int(self.cmb_year.currentData())

        weeks = {w for w, cb in self.week_checks.items() if cb.isChecked()}
        set_employee_excl_weeks(self.db, y, uid, weeks, actor_name=self.current_user.get("name", ""))

        # highlight updates in planning
        self.refresh_all()

    def refresh_all(self) -> None:
        # summary + planning blocks
        self._refresh_summary()

        for i in reversed(range(self.months_layout.count())):
            w = self.months_layout.itemAt(i).widget()
            if w is not None:
                w.setParent(None)

        months = self._selected_months()
        if not months:
            self.months_layout.addWidget(QLabel("Nincs kiválasztott hónap. Pipáld ki fent a hónapokat."))
        else:
            for m in months:
                blk = MonthBlock(self.db, self, self.year, m)
                self.months_layout.addWidget(blk)
            self.months_layout.addStretch(1)

        # employees tab refresh (list + current selection)
        if hasattr(self, "lst_users"):
            self._employees_refresh_user_list()
            # keep selection and reload details
            self._employees_load_selected_user()
