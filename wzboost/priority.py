"""Priorité au jeu : pendant que Warzone tourne, les applis choisies passent en
priorité basse ou sont suspendues, puis sont remises comme avant à la fermeture du jeu.
Le processus du jeu lui-même n'est jamais ouvert ni modifié."""
from __future__ import annotations

import psutil

from . import lock
from .store import backup

DEFAULT_APPS: dict[str, bool] = {
    "chrome.exe": True,
    "msedge.exe": True,
    "firefox.exe": True,
    "opera.exe": True,
    "brave.exe": True,
    "spotify.exe": True,
    "onedrive.exe": True,
    "discord.exe": False,  # décoché par défaut : suspendre Discord coupe le vocal
}

MODE_LOW = "low"
MODE_SUSPEND = "suspend"


class PriorityManager:
    def __init__(self) -> None:
        self.touched: dict[int, dict] = {}
        self._recover()

    def _recover(self) -> None:
        """Après un crash, remet les processus encore suspendus / bridés."""
        saved = backup.get("priority_touched") or {}
        table = lock.process_table()
        for pid_s, info in saved.items():
            pid = int(pid_s)
            if table.get(pid) == info["name"]:
                self._undo(pid, info)
        backup.delete("priority_touched")

    def _persist(self) -> None:
        if self.touched:
            backup.set("priority_touched", {str(k): v for k, v in self.touched.items()})
        else:
            backup.delete("priority_touched")

    def update(self, table: dict[int, str], game_running: bool, apps: set[str], mode: str) -> None:
        if not game_running:
            self.release()
            return
        changed = False
        for pid, name in table.items():
            if name not in apps or pid in self.touched or name in lock.TARGET_PROCESSES or lock.is_capture_app(name):
                continue
            try:
                p = psutil.Process(pid)
                info = {"name": name, "mode": mode, "priority": p.nice()}
                if mode == MODE_SUSPEND:
                    p.suspend()
                else:
                    p.nice(psutil.IDLE_PRIORITY_CLASS)
                self.touched[pid] = info
                changed = True
            except (psutil.Error, OSError):
                continue
        # Oublier les processus fermés entre-temps.
        for pid in [pid for pid in self.touched if pid not in table]:
            del self.touched[pid]
            changed = True
        if changed:
            self._persist()

    @staticmethod
    def _undo(pid: int, info: dict) -> None:
        try:
            p = psutil.Process(pid)
            if info["mode"] == MODE_SUSPEND:
                p.resume()
            else:
                p.nice(info["priority"])
        except (psutil.Error, OSError):
            pass

    def release(self) -> None:
        if not self.touched:
            return
        for pid, info in list(self.touched.items()):
            self._undo(pid, info)
        self.touched.clear()
        self._persist()

    def summary(self) -> str:
        if not self.touched:
            return "Aucune appli bridée."
        names = sorted({i["name"] for i in self.touched.values()})
        return f"{len(self.touched)} processus bridés : " + ", ".join(names)
