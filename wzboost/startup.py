"""Gestionnaire de démarrage : même mécanisme que le Gestionnaire des tâches (StartupApproved),
donc réversible et reconnu par Windows. Chaque désactivation passe par le moteur de sauvegarde."""
from __future__ import annotations

import hashlib
import os
import winreg
from dataclasses import dataclass
from pathlib import Path

from . import actions as A
from .catalog import SAFE, UTweak

CAT_STARTUP = "Démarrage"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
DISABLED = bytes([3, 0, 0, 0]) + bytes(8)


@dataclass
class StartupEntry:
    name: str
    command: str
    source: str          # libellé lisible
    approved_root: str   # HKCU / HKLM
    approved_sub: str    # Run / Run32 / StartupFolder

    @property
    def key(self) -> str:
        return hashlib.md5(f"{self.source}|{self.name}".encode()).hexdigest()[:10]

    def enabled(self) -> bool:
        v = A.reg_get(self.approved_root, rf"{APPROVED}\{self.approved_sub}", self.name)
        if v is None or not isinstance(v[0], (bytes, bytearray)) or not v[0]:
            return True
        return v[0][0] % 2 == 0


def _run_values(root: str, path: str) -> list[tuple[str, str]]:
    out = []
    try:
        with winreg.OpenKey(A.ROOTS[root], path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                n, v, _ = winreg.EnumValue(k, i)
                out.append((n, str(v)))
    except OSError:
        pass
    return out


def list_entries() -> list[StartupEntry]:
    entries = [StartupEntry(n, c, "Registre utilisateur", "HKCU", "Run") for n, c in _run_values("HKCU", RUN)]
    entries += [StartupEntry(n, c, "Registre machine", "HKLM", "Run") for n, c in _run_values("HKLM", "SOFTWARE" + RUN[8:])]
    entries += [StartupEntry(n, c, "Registre machine (32 bits)", "HKLM", "Run32")
                for n, c in _run_values("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run")]
    folders = [(Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup", "HKCU",
                "Dossier Démarrage"),
               (Path(os.environ.get("PROGRAMDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup", "HKLM",
                "Dossier Démarrage (tous)")]
    for folder, root, label in folders:
        if folder.is_dir():
            for f in folder.iterdir():
                if f.name.lower() != "desktop.ini":
                    entries.append(StartupEntry(f.name, str(f), label, root, "StartupFolder"))
    return entries


def entry_tweak(e: StartupEntry) -> UTweak:
    return UTweak(f"st_{e.key}", CAT_STARTUP, f"Démarrage : {e.name}", e.command, SAFE,
                  lambda _o: [A.Reg(e.approved_root, rf"{APPROVED}\{e.approved_sub}", e.name, DISABLED, "BINARY")],
                  in_profiles=False)
