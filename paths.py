from __future__ import annotations

import os
import sys
from pathlib import Path


def app_base_dir() -> Path:
    # exe mappa (PyInstaller), vagy projekt root (dev)
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_config_path() -> Path:
    return (app_base_dir() / 'config.ini').resolve()


def default_db_path_next_to_exe() -> Path:
    return (app_base_dir() / 'data' / 'tervezo.db').resolve()


def ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def normalize_path(p: str) -> str:
    p = p.strip().strip('"')
    return os.path.normpath(p)
