from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
import os
import subprocess
import csv

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.db import Database
from app.repo import (
    get_day_types_for_month,
    get_default_year,
    get_leave_balance_for_user_year,
    get_leave_marks_for_month,
    leave_summary_for_year,
    leave_summary_for_year_and_month,
    list_leave_module_users,
    set_leave_mark,
)
from app.exporter import (
    UserRow,
    export_leave_month_to_pdf,
    export_leave_month_to_xlsx,
    export_leave_year_to_pdf,
    export_leave_year_to_xlsx,
)

YEAR_MIN = 2020
YEAR_MAX = 2040

MARKS = ["", "X", "SZ", "HO", "IT"]

MARK_TEXT_COLORS = {
    "": QColor("#222"),
    "X": QColor("#0f5132"),   # Szabadság
    "SZ": QColor("#842029"),  # Halaszthatatlan szabadság
    "HO": QColor("#055160"),
    "IT": QColor("#664d03"),
}

BG_WORKDAY = QColor("#ffffff")
BG_HOLIDAY = QColor("#f2f2f2")

TINTS = {
    "": None,
    "X": QColor("#d1e7dd"),
    "SZ": QColor("#f8d7da"),
    "HO": QColor("#cff4fc"),
    "IT": QColor("#fff3cd"),
}


def _qitem(text: str, align: Qt.AlignmentFlag | None = None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if align is not None:
        it.setTextAlignment(int(align))
    return it


def _mix(c1: QColor, c2: QColor, a: float) -> QColor:
    a = max(0.0, min(1.0, float(a)))
    r = round(c1.red() * (1 - a) + c2.red() * a)
    g = round(c1.green() * (1 - a) + c2.green() * a)
    b = round(c1.blue() * (1 - a) + c2.blue() * a)
    return QColor(r, g, b)


def _apply_cell_style(item: QTableWidgetItem, *, is_holiday: bool, mark: str) -> None:
    base_bg = BG_HOLIDAY if is_holiday else BG_WORKDAY
    tint = TINTS.get(mark)
    if tint is None:
        bg = base_bg
    else:
        bg = _mix(base_bg, tint, 0.45 if not is_holiday else 0.35)

    item.setBackground(bg)
    item.setForeground(MARK_TEXT_COLORS.get(mark, QColor("#222")))

    f = item.font()
    f.setBold(bool(mark))
    item.setFont(f)

    if is_holiday and mark == "":
        f2 = item.font()
        f2.setItalic(True)
        item.setFont(f2)


@dataclass
class _UserRow:
    user_id: int
    name: str


class LeavePlannerWindow(QWidget):
    def __init__(self, db: Database, session_user: dict, year: int | None = None) -> None:
        super().__init__()
        self.db = db
        self.session_user = session_user
        self.session_user_id = int(session_user.get("id", 0) or 0)

        if year is None:
            try:
                dy = get_default_year(self.db)
                self.year = int(dy) if dy else int(datetime.now().year)
            except Exception:
                self.year = int(datetime.now().year)
        else:
            self.year = int(year)

        self.month = int(datetime.now().month)

        self._users: list[_UserRow] = []
        self._day_types: dict[str, str] = {}
        self._marks: dict[tuple[int, str], str] = {}

        self._build_ui()
        self.reload_all()

    # -----------------------------
    # Helpers: open file
    # -----------------------------

    def _open_file(self, path: str | Path) -> None:
        p = str(path)
        try:
            os.startfile(p)  # Windows
            return
        except Exception:
            pass
        try:
            subprocess.Popen(["cmd", "/c", "start", "", p], shell=True)
        except Exception as e:
            QMessageBox.warning(self, "Megnyitás hiba", f"Nem sikerült megnyitni:\n{p}\n\n{e}")

    def _prompt_open_file(self, title: str, path: str | Path) -> None:
        p = str(path)
        m = QMessageBox(self)
        m.setWindowTitle("Kész")
        m.setText(f"{title} elkészült:\n{p}")
        btn_open = m.addButton("Megnyitás", QMessageBox.AcceptRole)
        m.addButton("OK", QMessageBox.RejectRole)
        m.exec()
        if m.clickedButton() == btn_open:
            self._open_file(p)

    # -----------------------------
    # CSV Logging
    # -----------------------------

    def _log_path_for_today(self) -> Path:
        base = Path(str(self.db.db_path)).parent if self.db.db_path else Path.cwd()
        logs_dir = base / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        return logs_dir / f"leave_planner_{datetime.now().strftime('%Y%m%d')}.csv"

    def _ensure_log_header(self, p: Path) -> None:
        if p.exists() and p.stat().st_size > 0:
            return
        with p.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["timestamp", "actor", "user_id", "user_name", "date", "old_mark", "new_mark", "year", "month"])

    def _append_log_csv(self, *, actor: str, user_id: int, user_name: str, ymd: str, old_mark: str, new_mark: str) -> None:
        try:
            p = self._log_path_for_today()
            self._ensure_log_header(p)
            with p.open("a", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow([
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    actor,
                    user_id,
                    user_name,
                    ymd,
                    old_mark,
                    new_mark,
                    self.year,
                    self.month,
                ])
        except Exception:
            pass

    def open_log_file(self) -> None:
        p = self._log_path_for_today()
        if not p.exists():
            QMessageBox.information(self, "Napló", f"Még nincs naplófájl:\n{p}")
            return
        self._open_file(p)

    # -----------------------------
    # UI
    # -----------------------------

    def _build_ui(self) -> None:
        self.setWindowTitle("Szabadság tervező")

        root = QVBoxLayout(self)

        controls = QHBoxLayout()
        root.addLayout(controls)

        controls.addWidget(QLabel("Év:"))
        self.cmb_year = QComboBox()
        self.cmb_year.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        for y in range(YEAR_MIN, YEAR_MAX + 1):
            self.cmb_year.addItem(str(y), y)
        self.cmb_year.setCurrentText(str(self.year))
        self.cmb_year.currentIndexChanged.connect(self._on_year_changed)
        controls.addWidget(self.cmb_year)

        controls.addSpacing(12)

        controls.addWidget(QLabel("Hónap:"))
        self.cmb_month = QComboBox()
        for m in range(1, 13):
            self.cmb_month.addItem(f"{m:02d}", m)
        self.cmb_month.setCurrentIndex(self.month - 1)
        self.cmb_month.currentIndexChanged.connect(self._on_month_changed)
        controls.addWidget(self.cmb_month)

        self.btn_prev = QPushButton("◀")
        self.btn_next = QPushButton("▶")
        self.btn_prev.clicked.connect(lambda: self._step_month(-1))
        self.btn_next.clicked.connect(lambda: self._step_month(+1))
        controls.addWidget(self.btn_prev)
        controls.addWidget(self.btn_next)

        controls.addStretch(1)

        self.btn_pdf_month = QPushButton("Export PDF (havi)")
        self.btn_xlsx_month = QPushButton("Export Excel (havi)")
        self.btn_pdf_year = QPushButton("Export PDF (éves)")
        self.btn_xlsx_year = QPushButton("Export Excel (éves)")

        self.btn_pdf_month.clicked.connect(self.export_pdf_month)
        self.btn_xlsx_month.clicked.connect(self.export_xlsx_month)
        self.btn_pdf_year.clicked.connect(self.export_pdf_year)
        self.btn_xlsx_year.clicked.connect(self.export_xlsx_year)

        controls.addWidget(self.btn_pdf_month)
        controls.addWidget(self.btn_xlsx_month)
        controls.addWidget(self.btn_pdf_year)
        controls.addWidget(self.btn_xlsx_year)

        gb_legend = QGroupBox("Jelmagyarázat")
        root.addWidget(gb_legend)
        hl = QHBoxLayout(gb_legend)
        hl.addWidget(QLabel("X = Szabadság"))
        hl.addSpacing(12)
        hl.addWidget(QLabel("SZ = Halaszthatatlan szabadság"))
        hl.addSpacing(12)
        hl.addWidget(QLabel("HO = Home Office"))
        hl.addSpacing(12)
        hl.addWidget(QLabel("IT = IT"))
        hl.addStretch(1)

        gb_summary = QGroupBox("Összesítő")
        root.addWidget(gb_summary)
        v_sum = QVBoxLayout(gb_summary)

        self.tbl_summary = QTableWidget()
        self.tbl_summary.setColumnCount(7)
        self.tbl_summary.setHorizontalHeaderLabels(
            ["Név", "Keret", "Éves felhasznált", "Hátra", "Havi felhasznált", "HO", "IT"]
        )
        self.tbl_summary.setAlternatingRowColors(True)
        self.tbl_summary.horizontalHeader().setStretchLastSection(True)
        v_sum.addWidget(self.tbl_summary)

        gb_cal = QGroupBox("Naptár / jelölés")
        root.addWidget(gb_cal, 1)
        v_cal = QVBoxLayout(gb_cal)

        self.lbl_hint = QLabel("Jelölés: katt a cellára → vált ('' → X → SZ → HO → IT → '').")
        v_cal.addWidget(self.lbl_hint)

        self.tbl_calendar = QTableWidget()
        self.tbl_calendar.setAlternatingRowColors(True)
        self.tbl_calendar.cellClicked.connect(self._on_cell_clicked)
        v_cal.addWidget(self.tbl_calendar, 1)

        log_row = QHBoxLayout()
        root.addLayout(log_row)

        self.lbl_logfile = QLabel("")
        self.lbl_logfile.setStyleSheet("color:#555;")
        log_row.addWidget(self.lbl_logfile, 1)

        self.btn_open_log = QPushButton("CSV napló megnyitása")
        self.btn_open_log.clicked.connect(self.open_log_file)
        log_row.addWidget(self.btn_open_log)

    # -----------------------------
    # Data loading
    # -----------------------------

    def reload_all(self) -> None:
        self.year = int(self.cmb_year.currentData())
        self.month = int(self.cmb_month.currentData())

        users = list_leave_module_users(self.db, self.year)
        self._users = [_UserRow(int(u["id"]), str(u["name"])) for u in users]

        self._day_types = get_day_types_for_month(self.db, self.year, self.month)
        self._marks = get_leave_marks_for_month(self.db, self.year, self.month)

        self._refresh_calendar()
        self._refresh_summary()
        self.lbl_logfile.setText(f"CSV napló: {self._log_path_for_today()}")

    # -----------------------------
    # Summary
    # -----------------------------

    def _refresh_summary(self) -> None:
        month_rows = leave_summary_for_year_and_month(self.db, self.year, self.month)
        year_rows = leave_summary_for_year(self.db, self.year)

        month_sum = {int(r["user_id"]): r for r in month_rows}
        year_sum = {int(r["user_id"]): r for r in year_rows}

        self.tbl_summary.setRowCount(len(self._users))

        for row_idx, u in enumerate(self._users):
            ms = month_sum.get(u.user_id, {})
            ys = year_sum.get(u.user_id, {})

            used_m = float(ms.get("used_days", 0) or 0)
            ho_m = float(ms.get("ho_days", 0) or 0)
            it_m = float(ms.get("it_days", 0) or 0)
            used_y = float(ys.get("used_days", 0) or 0)

            bal = get_leave_balance_for_user_year(self.db, self.year, u.user_id)
            quota_total = float(bal.get("total_quota_days", 0) or 0)
            remaining = quota_total - used_y

            self.tbl_summary.setItem(row_idx, 0, _qitem(u.name))
            self.tbl_summary.setItem(row_idx, 1, _qitem(f"{quota_total:.1f}", Qt.AlignRight))
            self.tbl_summary.setItem(row_idx, 2, _qitem(f"{used_y:.1f}", Qt.AlignRight))
            self.tbl_summary.setItem(row_idx, 3, _qitem(f"{remaining:.1f}", Qt.AlignRight))
            self.tbl_summary.setItem(row_idx, 4, _qitem(f"{used_m:.1f}", Qt.AlignRight))
            self.tbl_summary.setItem(row_idx, 5, _qitem(f"{ho_m:.1f}", Qt.AlignRight))
            self.tbl_summary.setItem(row_idx, 6, _qitem(f"{it_m:.1f}", Qt.AlignRight))

            if self.session_user_id and u.user_id == self.session_user_id:
                for c in range(self.tbl_summary.columnCount()):
                    item = self.tbl_summary.item(row_idx, c)
                    if item:
                        item.setBackground(QColor("#e2e3ff"))

        self.tbl_summary.resizeColumnsToContents()

    # -----------------------------
    # Calendar
    # -----------------------------

    def _days_in_month(self, year: int, month: int) -> int:
        d = date(year, month, 28) + timedelta(days=4)
        last = d.replace(day=1) - timedelta(days=1)
        return int(last.day)

    def _refresh_calendar(self) -> None:
        days = self._days_in_month(self.year, self.month)

        self.tbl_calendar.blockSignals(True)
        try:
            self.tbl_calendar.clear()
            self.tbl_calendar.setRowCount(len(self._users))
            self.tbl_calendar.setColumnCount(1 + days)

            headers = ["Név"] + [f"{d:02d}" for d in range(1, days + 1)]
            self.tbl_calendar.setHorizontalHeaderLabels(headers)

            for r, u in enumerate(self._users):
                self.tbl_calendar.setItem(r, 0, _qitem(u.name))

                for d in range(1, days + 1):
                    ymd = date(self.year, self.month, d).strftime("%Y-%m-%d")
                    mark = self._marks.get((u.user_id, ymd), "")
                    it = _qitem(mark, Qt.AlignCenter)

                    day_type = self._day_types.get(ymd, "WORKDAY")
                    is_holiday = (day_type == "HOLIDAY")

                    _apply_cell_style(it, is_holiday=is_holiday, mark=str(mark))
                    it.setToolTip(f"{ymd}  ({'Ünnep/hétvége' if is_holiday else 'Munkanap'})")
                    self.tbl_calendar.setItem(r, d, it)

            self.tbl_calendar.resizeColumnsToContents()
            self.tbl_calendar.horizontalHeader().setStretchLastSection(True)
        finally:
            self.tbl_calendar.blockSignals(False)

    # -----------------------------
    # Mark editing
    # -----------------------------

    def _on_cell_clicked(self, row: int, col: int) -> None:
        if col == 0:
            return
        if row < 0 or row >= len(self._users):
            return

        u = self._users[row]
        day = col
        ymd = date(self.year, self.month, day).strftime("%Y-%m-%d")

        current = self._marks.get((u.user_id, ymd), "")
        try:
            idx = MARKS.index(current)
        except ValueError:
            idx = 0
        new_mark = MARKS[(idx + 1) % len(MARKS)]

        try:
            actor = str(self.session_user.get("name", ""))
            set_leave_mark(self.db, self.year, u.user_id, ymd, new_mark, actor)

            self._append_log_csv(
                actor=actor,
                user_id=u.user_id,
                user_name=u.name,
                ymd=ymd,
                old_mark=str(current),
                new_mark=str(new_mark),
            )

            self._marks[(u.user_id, ymd)] = new_mark
            self._refresh_calendar()
            self._refresh_summary()
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Jelölés mentése sikertelen:\n{e}")

    # -----------------------------
    # Export
    # -----------------------------

    def _export_users(self) -> list[UserRow]:
        return [UserRow(u.user_id, u.name) for u in self._users]

    def export_pdf_month(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        fn, _ = QFileDialog.getSaveFileName(
            self,
            "PDF export (havi)",
            f"szabadsag_havi_{self.year}_{self.month:02d}_{stamp}.pdf",
            "PDF (*.pdf)",
        )
        if not fn:
            return
        try:
            export_leave_month_to_pdf(
                fn,
                year=self.year,
                month=self.month,
                users=self._export_users(),
                day_types=self._day_types,
                marks=self._marks,
                generated_at=datetime.now(),
            )
            self._prompt_open_file("PDF (havi)", fn)
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"PDF export sikertelen:\n{e}")

    def export_xlsx_month(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        fn, _ = QFileDialog.getSaveFileName(
            self,
            "Excel export (havi)",
            f"szabadsag_havi_{self.year}_{self.month:02d}_{stamp}.xlsx",
            "Excel (*.xlsx)",
        )
        if not fn:
            return
        try:
            export_leave_month_to_xlsx(
                fn,
                year=self.year,
                month=self.month,
                users=self._export_users(),
                day_types=self._day_types,
                marks=self._marks,
            )
            self._prompt_open_file("Excel (havi)", fn)
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Excel export sikertelen:\n{e}")

    def export_pdf_year(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        fn, _ = QFileDialog.getSaveFileName(
            self,
            "PDF export (éves)",
            f"szabadsag_eves_{self.year}_{stamp}.pdf",
            "PDF (*.pdf)",
        )
        if not fn:
            return

        try:
            users = self._export_users()

            def _day_types(y: int, m: int):
                return get_day_types_for_month(self.db, y, m)

            def _marks(y: int, m: int):
                return get_leave_marks_for_month(self.db, y, m)

            export_leave_year_to_pdf(
                fn,
                year=self.year,
                users=users,
                get_day_types_for_month=_day_types,
                get_marks_for_month=_marks,
                generated_at=datetime.now(),
            )
            self._prompt_open_file("PDF (éves)", fn)
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Éves PDF export sikertelen:\n{e}")

    def export_xlsx_year(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        fn, _ = QFileDialog.getSaveFileName(
            self,
            "Excel export (éves)",
            f"szabadsag_eves_{self.year}_{stamp}.xlsx",
            "Excel (*.xlsx)",
        )
        if not fn:
            return

        try:
            users = self._export_users()

            def _day_types(y: int, m: int):
                return get_day_types_for_month(self.db, y, m)

            def _marks(y: int, m: int):
                return get_leave_marks_for_month(self.db, y, m)

            export_leave_year_to_xlsx(
                fn,
                year=self.year,
                users=users,
                get_day_types_for_month=_day_types,
                get_marks_for_month=_marks,
            )
            self._prompt_open_file("Excel (éves)", fn)
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Éves Excel export sikertelen:\n{e}")

    # -----------------------------
    # Events
    # -----------------------------

    def _on_year_changed(self) -> None:
        self.reload_all()

    def _on_month_changed(self) -> None:
        self.reload_all()

    def _step_month(self, delta: int) -> None:
        m = int(self.cmb_month.currentData())
        y = int(self.cmb_year.currentData())

        m += delta
        if m < 1:
            m = 12
            y -= 1
        elif m > 12:
            m = 1
            y += 1

        y = max(YEAR_MIN, min(YEAR_MAX, y))

        self.cmb_year.setCurrentText(str(y))
        self.cmb_month.setCurrentIndex(m - 1)
        self.reload_all()