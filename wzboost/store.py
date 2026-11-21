"""Stockage persistant : sauvegardes d'origine (pour tout annuler) et réglages."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "WZBoost"


class JsonStore:
    def __init__(self, filename: str):
        APP_DIR.mkdir(parents=True, exist_ok=True)
        self.path = APP_DIR / filename
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        try:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._data = {}

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._save()

    def delete(self, key: str) -> None:
        with self._lock:
            if key in self._data:
                del self._data[key]
                self._save()

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._data.keys())

    def __contains__(self, key: str) -> bool:
        with self._lock:
            return key in self._data

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)


# backup.json : valeurs d'origine à restaurer. settings.json : préférences de l'utilisateur.
backup = JsonStore("backup.json")
settings = JsonStore("settings.json")
