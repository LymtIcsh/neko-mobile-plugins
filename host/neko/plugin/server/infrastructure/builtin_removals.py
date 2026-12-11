"""Persistent source removal without deleting APK or manually maintained files."""
from __future__ import annotations

import os
from pathlib import Path
import threading

from plugin.server.domain.errors import ServerDomainError
from plugin.settings import BUILTIN_PLUGIN_CONFIG_ROOT

FILENAME = "plugin_source_removals.json"
_lock = threading.RLock()


def is_builtin(config_path: Path) -> bool:
    return config_path.resolve().is_relative_to(Path(BUILTIN_PLUGIN_CONFIG_ROOT).resolve())


def _key(config_path: Path) -> str:
    path = config_path.resolve()
    root = Path(BUILTIN_PLUGIN_CONFIG_ROOT).resolve()
    if path.is_relative_to(root):
        return "builtin:" + path.parent.relative_to(root).as_posix()
    return "manual:" + os.path.normcase(str(path))


def _read() -> dict[str, bool]:
    from utils.config_manager import get_config_manager

    try:
        value = get_config_manager(migrate=False).load_json_config(FILENAME)
    except FileNotFoundError:
        return {}
    except Exception as error:
        raise ServerDomainError(code="PLUGIN_REMOVAL_STORE_UNAVAILABLE", message="Plugin removal policy is unreadable", status_code=503) from error
    if not isinstance(value, dict) or value.get("schema") != 1 or not isinstance(value.get("removed"), dict):
        raise ServerDomainError(code="PLUGIN_REMOVAL_STORE_INVALID", message="Plugin removal policy is invalid", status_code=503)
    removed = value["removed"]
    if any(not isinstance(key, str) or not isinstance(flag, bool) for key, flag in removed.items()):
        raise ServerDomainError(code="PLUGIN_REMOVAL_STORE_INVALID", message="Plugin removal policy contains invalid entries", status_code=503)
    return removed


def is_removed(config_path: Path) -> bool:
    with _lock:
        removed = _read().get(_key(config_path), False)
        if removed and not is_builtin(config_path):
            from plugin.server.application.install_source import get_install_source_manager

            manager = get_install_source_manager()
            if manager is not None and not manager.is_degraded:
                entry = manager.entry_for_directory(config_path.parent, include_removed=False)
                if entry is not None and entry.channel in {"market", "imported"}:
                    return False
        return removed


def set_removed(config_path: Path, removed: bool) -> None:
    from utils.config_manager import get_config_manager

    with _lock:
        value = dict(_read())
        key = _key(config_path)
        if removed:
            value[key] = True
        else:
            value.pop(key, None)
        try:
            result = get_config_manager(migrate=False).save_json_config(FILENAME, {"schema": 1, "removed": value})
            if result is False:
                raise OSError("removal policy was not persisted")
        except Exception as error:
            raise ServerDomainError(code="PLUGIN_REMOVAL_STORE_UNAVAILABLE", message="Plugin removal policy could not be saved", status_code=503) from error
