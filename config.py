from __future__ import annotations

import configparser
from pathlib import Path

from app.paths import default_config_path


def ensure_default_config_exists() -> Path:
    path = default_config_path()
    if not path.exists():
        path.write_text('[paths]\n', encoding='utf-8')
    return path


def read_config() -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    path = default_config_path()
    try:
        cfg.read(path, encoding='utf-8')
    except UnicodeDecodeError:
        cfg.read(path, encoding='cp1250')
    return cfg


def get_path_value(key: str) -> str | None:
    cfg = read_config()
    if cfg.has_section('paths') and cfg.has_option('paths', key):
        v = cfg.get('paths', key).strip()
        return v or None
    return None


def set_path_value(key: str, value: str) -> None:
    cfg = read_config()
    if not cfg.has_section('paths'):
        cfg.add_section('paths')
    cfg.set('paths', key, value)
    with open(default_config_path(), 'w', encoding='utf-8') as f:
        cfg.write(f)


def get_config_db_path() -> str | None:
    return get_path_value('db_path')


def set_config_db_path(p: str) -> None:
    set_path_value('db_path', p)


def get_export_dir() -> str | None:
    return get_path_value('export_dir')
