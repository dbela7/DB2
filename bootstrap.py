from __future__ import annotations

from PySide6.QtWidgets import QMainWindow

from app.config import ensure_default_config_exists
from app.db import Database
from app.schema import init_schema
from ui.login import LoginWidget
from ui.main_window import MainWindow


def bootstrap_app() -> QMainWindow:
    ensure_default_config_exists()

    db = Database()
    db.connect_or_prompt_and_connect(parent=None)
    init_schema(db)

    main = MainWindow(db=db)

    login = LoginWidget(
        db=db,
        on_logged_in=lambda user, lock_acquired: _finish_login(main, user, lock_acquired),
    )
    main.setCentralWidget(login)
    main.resize(520, 260)
    return main


def _finish_login(main: MainWindow, user: dict, lock_acquired: bool) -> None:
    # Create a fresh main page widget (avoids "already deleted" issues)
    page = main.build_main_page()
    main.setCentralWidget(page)
    main.set_session(user, lock_acquired)
    main.resize(900, 600)