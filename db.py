import sqlite3
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from app.config import get_config_db_path, set_config_db_path
from app.paths import default_db_path_next_to_exe, ensure_dir, normalize_path


class Database:
    def __init__(self) -> None:
        self.db_path: Path | None = None
        self.conn: sqlite3.Connection | None = None

    def _connect(self, db_path: Path) -> None:
        ensure_dir(db_path.parent)

        conn = sqlite3.connect(str(db_path), timeout=8.0)
        conn.row_factory = sqlite3.Row

        # Stabilabb beállítások (megosztás esetén is)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 8000;")
        conn.execute("PRAGMA journal_mode = DELETE;")
        conn.execute("PRAGMA synchronous = FULL;")

        self.conn = conn
        self.db_path = db_path

    # --- NEW: headless connect (no Qt) ---
    def connect_path(self, db_path: str | Path) -> None:
        """Connect to an explicit DB path without any GUI prompts."""
        p = Path(normalize_path(str(db_path)))
        self._connect(p)

    # --- NEW: headless connect using config.ini, no dialogs ---
    def connect_from_config_only(self) -> None:
        """Try config.ini db_path only. Raise if missing/unopenable (no GUI)."""
        cfg_path = get_config_db_path()
        if not cfg_path:
            raise RuntimeError("config.ini [paths] db_path nincs beállítva.")
        self._connect(Path(normalize_path(cfg_path)))

    def connect_or_prompt_and_connect(self, parent=None) -> None:
        """
        Sorrend:
        1) config.ini [paths] db_path
        2) exe/script mellett data\\tervezo.db
        3) tallózás
        """
        # 1) config.ini
        cfg_path = get_config_db_path()
        if cfg_path:
            p = Path(normalize_path(cfg_path))
            try:
                self._connect(p)
                return
            except Exception as e:
                QMessageBox.warning(
                    parent,
                    "Adatbázis hiba",
                    f"A config.ini-ben megadott DB nem nyitható:\n{p}\n\nHiba: {e}\n\n"
                    "Megpróbálom az exe melletti adatbázist, vagy válassz másikat."
                )
                self.conn = None
                self.db_path = None

        # 2) exe mellett
        candidate = default_db_path_next_to_exe()
        try:
            self._connect(candidate)
            return
        except Exception:
            self.conn = None
            self.db_path = None

        # 3) tallózás
        self._prompt_for_db(parent)

    def _prompt_for_db(self, parent=None) -> None:
        QMessageBox.information(
            parent,
            "Adatbázis kiválasztása",
            "Nem található használható adatbázis.\n\n"
            "Válaszd ki a meglévő SQLite fájlt, vagy adj meg egy új fájlnevet (a program létrehozza)."
        )

        file_path, _ = QFileDialog.getSaveFileName(
            parent,
            "SQLite adatbázis kiválasztása / létrehozása",
            "",
            "SQLite DB (*.db);;Minden fájl (*.*)"
        )
        if not file_path:
            raise SystemExit("Nem lett kiválasztva adatbázis fájl.")

        p = Path(normalize_path(file_path))
        self._connect(p)

        # Mentsük el config.ini-be
        set_config_db_path(str(p))

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        assert self.conn is not None
        return self.conn.execute(sql, params)

    def executemany(self, sql: str, seq_of_params) -> sqlite3.Cursor:
        assert self.conn is not None
        return self.conn.executemany(sql, seq_of_params)

    def commit(self) -> None:
        assert self.conn is not None
        self.conn.commit()

    def close(self) -> None:
        if self.conn:
            self.conn.close()
        self.conn = None
        self.db_path = None
