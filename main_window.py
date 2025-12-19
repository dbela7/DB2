from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,
    QMainWindow,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QMessageBox,
)

from app.repo import audit


class MainWindow(QMainWindow):
    """
    Main application window.

    Flow:
      - bootstrap creates MainWindow(db)
      - shows LoginWidget as central widget
      - on login: _finish_login() -> build_main_page() -> setCentralWidget(root)
      - on logout: show_login() -> setCentralWidget(LoginWidget)
    """

    def __init__(self, db):
        super().__init__()
        self.db = db

        self.current_user: Optional[dict] = None
        self.lock_acquired: bool = False

        # Root (main menu page) is built on demand to avoid deleted-widget issues.
        self.root: Optional[QWidget] = None

        # Keep references to child windows so they don't get garbage collected
        self._child_windows: list[QMainWindow] = []

        self.setWindowTitle("DB-R")
        self.resize(520, 260)

    # ---------- Login / Session ----------

    def _finish_login(self, user: dict, lock_acquired: bool) -> None:
        """
        Called after successful login.
        Builds (or rebuilds) main page and switches central widget.
        """
        self.root = self.build_main_page()
        self.setCentralWidget(self.root)
        self.set_session(user, lock_acquired)
        self.resize(900, 600)

    def set_session(self, user: dict, lock_acquired: bool) -> None:
        """
        Stores session + updates UI state.
        NOTE: main page widgets exist only after build_main_page()
        """
        self.current_user = user
        self.lock_acquired = bool(lock_acquired)

        # Update labels/buttons if they exist
        if getattr(self, "lbl_user", None) is not None:
            name = user.get("name", "")
            role = user.get("role", "")
            self.lbl_user.setText(f"Belépve: {name} ({role})")

    def show_login(self) -> None:
        """
        Switch central widget back to login screen.
        Always creates a NEW LoginWidget instance (prevents 'already deleted' errors).
        """
        from ui.login import LoginWidget  # local import to avoid circular import

        login = LoginWidget(
            db=self.db,
            on_logged_in=lambda user, lock_acquired: self._finish_login(user, lock_acquired),
        )
        self.setCentralWidget(login)
        self.resize(520, 260)

    def logout(self) -> None:
        """
        Logout: audit, reset session, go back to login screen.
        """
        if not self.current_user:
            return

        try:
            audit(self.db, self.current_user.get("name", "?"), "LOGOUT", "")
        except Exception:
            # do not block logout on audit failure
            pass

        self.current_user = None
        self.lock_acquired = False

        # Close child windows on logout (optional but cleaner)
        try:
            for w in list(self._child_windows):
                try:
                    w.close()
                except Exception:
                    pass
            self._child_windows.clear()
        except Exception:
            pass

        self.show_login()

    # ---------- Main page ----------

    def build_main_page(self) -> QWidget:
        """
        Main menu / landing page after login.
        """
        root = QWidget(self)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        self.lbl_user = QLabel("Belépve: -")
        self.lbl_user.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.addWidget(self.lbl_user, 1)

        self.btn_logout = QPushButton("Kijelentkezés")
        self.btn_logout.clicked.connect(self.logout)
        header.addWidget(self.btn_logout, 0, Qt.AlignRight)

        layout.addLayout(header)

        # Buttons row(s)
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        self.btn_settings = QPushButton("Beállítások")
        self.btn_settings.clicked.connect(self.open_settings)
        row1.addWidget(self.btn_settings)

        self.btn_leave = QPushButton("Szabadság-tervező")
        self.btn_leave.clicked.connect(self.open_leave)
        row1.addWidget(self.btn_leave)

        self.btn_oncall = QPushButton("Készenlét-tervező")
        self.btn_oncall.clicked.connect(self.open_oncall)
        row1.addWidget(self.btn_oncall)

        layout.addLayout(row1)

        layout.addStretch(1)
        return root

    # ---------- Window openers ----------

    def open_settings(self) -> None:
        if not self.current_user:
            return
        try:
            from ui.settings_window import SettingsWindow
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Nem sikerült megnyitni a Beállítások ablakot:\n{e}")
            return

        w = SettingsWindow(self.db, self.current_user)
        self._child_windows.append(w)
        w.show()
        w.raise_()
        w.activateWindow()

    def open_leave(self) -> None:
        if not self.current_user:
            return
        # The actual leave planner window name may differ in your project.
        # Adjust import if needed.
        try:
            # Common variants in this project history:
            # from ui.leave_planner import LeavePlannerWindow
            # from ui.leave_planner import LeavePlanner
            from ui.leave_planner import LeavePlannerWindow  # type: ignore
            w = LeavePlannerWindow(self.db, self.current_user)
        except Exception:
            try:
                from ui.leave_planner import LeavePlanner  # type: ignore
                w = LeavePlanner(self.db, self.current_user)
            except Exception as e:
                QMessageBox.critical(self, "Hiba", f"Nem sikerült megnyitni a Szabadság-tervezőt:\n{e}")
                return

        self._child_windows.append(w)
        w.show()
        w.raise_()
        w.activateWindow()

    def open_oncall(self) -> None:
        if not self.current_user:
            return
        try:
            from ui.oncall_planner import OnCallPlanner
        except Exception as e:
            QMessageBox.critical(self, "Hiba", f"Nem sikerült megnyitni az Ügyelet-tervezőt:\n{e}")
            return

        w = OnCallPlanner(self.db, self.current_user)
        self._child_windows.append(w)
        w.show()
        w.raise_()
        w.activateWindow()

    # ---------- Qt events ----------

    def closeEvent(self, event) -> None:
        event.accept()