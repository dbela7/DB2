from __future__ import annotations

from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QComboBox, QPushButton, QMessageBox

from app.db import Database
from app.lock import get_lock_state, try_acquire_lock
from app.repo import list_active_users, audit


class LoginWidget(QWidget):
    def __init__(self, db: Database, on_logged_in):
        super().__init__()
        self.db = db
        self.on_logged_in = on_logged_in
        self.setWindowTitle('Biztonság szervezet - TERVEZŐ program (Bejelentkezés)')

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Felhasználó kiválasztása (jelszó nélkül):'))

        self.cmb = QComboBox()
        layout.addWidget(self.cmb)

        self.btn_login = QPushButton('Belépés')
        self.btn_login.clicked.connect(self.login)
        layout.addWidget(self.btn_login)

        self.lbl_lock = QLabel('')
        self.lbl_lock.setStyleSheet('color: #555;')
        layout.addWidget(self.lbl_lock)

        self.reload_users()

    def reload_users(self):
        self.cmb.clear()
        users = list_active_users(self.db)
        for u in users:
            self.cmb.addItem(f"{u['name']} ({u['role']})", u)
        self.refresh_lock_label()

    def refresh_lock_label(self):
        st = get_lock_state(self.db)
        if st.is_locked() and not st.is_expired():
            self.lbl_lock.setText(f"Jelenleg zárolva: {st.locked_by_name}")
        elif st.is_locked() and st.is_expired():
            self.lbl_lock.setText(f"Zárolás lejárt (5 perc): {st.locked_by_name}")
        else:
            self.lbl_lock.setText('Nincs zárolás.')

    def login(self):
        u = self.cmb.currentData()
        if not u:
            return

        name = u['name']
        role = u['role']
        user_id = u['id']

        if role == 'ADMIN':
            audit(self.db, name, 'LOGIN_ADMIN', 'Admin belépés (Beállítások engedélyezett)')
            self.on_logged_in(u, lock_acquired=False)
            return

        ok = try_acquire_lock(self.db, user_id=user_id, user_name=name)
        if not ok:
            st = get_lock_state(self.db)
            QMessageBox.warning(
                self,
                'Zárolt a program',
                f"A programot jelenleg használja: {st.locked_by_name}\n\n"
                'Ha 5 percig nincs aktivitás, a zárolás automatikusan lejár.\n'
                'Admin a Beállításokban feloldhatja.'
            )
            self.refresh_lock_label()
            return

        audit(self.db, name, 'LOGIN_USER', 'User belépés + lock megszerezve')
        self.on_logged_in(u, lock_acquired=True)
