"""Verrou sur les jeux pris en charge, détection du jeu et processus à ne jamais toucher.

Les noms de processus autorisés sont figés dans games.py, dans le code. Aucune option de
l'interface, aucun fichier de configuration ni argument de ligne de commande ne
les modifie : une fois compilé, l'exécutable ne s'active que pour ces processus.

La détection n'ouvre AUCUN handle sur le processus du jeu : elle lit la liste
des processus via un instantané système (CreateToolhelp32Snapshot) et l'identifiant
de la fenêtre au premier plan. Le jeu n'est ni lu, ni modifié, ni injecté.
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass

from .games import GAMES, Game, by_process

TARGET_PROCESSES: frozenset[str] = frozenset().union(*(g.processes for g in GAMES))
LAUNCHERS: frozenset[str] = frozenset().union(*(g.launchers for g in GAMES))

# Logiciels de clip / capture que l'application ne ferme, ne suspend et ne bride JAMAIS, quelles que soient
# les listes de l'utilisateur (Game Booster, Priorité, fermeture GPU auto) : sinon les clips sautent.
CAPTURE_APPS: frozenset[str] = frozenset({
    # SteelSeries GG : Moments (clips), capture, surcouche, encodeur, Sonar, Engine
    "steelseriesgg.exe", "steelseriesggclient.exe", "steelseriesggez.exe", "steelseriesengine.exe",
    "steelseriesmoments.exe", "steelseriescapturesvc.exe", "ssoverlay.exe", "steelseriessonar.exe",
    "steelseriesprism.exe", "steelseriescvgamesense.exe", "ffmpeg.exe", "pydxgicap_dxgigpupref.exe",
    "gsdk-dxgidup-gpupref.exe", "dxgigpupref.exe",
    # Autres outils de clip courants
    "obs64.exe", "medal.exe", "nvidia share.exe", "nvcontainer.exe", "amdrsserv.exe", "radeonsoftware.exe",
})


def is_capture_app(name: str) -> bool:
    return name.lower() in CAPTURE_APPS

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD


def process_snapshot() -> dict[int, tuple[str, int]]:
    """Retourne {pid: (nom_en_minuscules, pid_parent)} pour tous les processus, sans ouvrir de handle."""
    table: dict[int, tuple[str, int]] = {}
    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE:
        return table
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            table[int(entry.th32ProcessID)] = (entry.szExeFile.lower(), int(entry.th32ParentProcessID))
            ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return table


def process_table() -> dict[int, str]:
    """Retourne {pid: nom_en_minuscules} pour tous les processus, sans ouvrir de handle."""
    return {pid: name for pid, (name, _) in process_snapshot().items()}


def protected_pids(snapshot: dict[int, tuple[str, int]] | None = None) -> frozenset[int]:
    """Processus que l'application ne ferme, ne suspend et ne bride JAMAIS, quelles que soient les listes :

    - les jeux, leurs lanceurs et tout ce que ceux-ci ont démarré (ex. la fenêtre WebView2 du lanceur
      Vodka, qui s'appelle msedgewebview2.exe comme celle de n'importe quelle autre appli) ;
    - ce qui a démarré le jeu (terminal qui exécute play.ps1, Playnite…) : un processus bridé transmet
      sa priorité basse à ceux qu'il lance ;
    - les logiciels de clip, et l'application elle-même (l'exe compilé tourne en deux processus).
    """
    snap = process_snapshot() if snapshot is None else snapshot
    roots = {pid for pid, (name, _) in snap.items() if name in TARGET_PROCESSES or name in LAUNCHERS}
    keep = set(roots)
    children: dict[int, list[int]] = {}
    for pid, (_, parent) in snap.items():
        children.setdefault(parent, []).append(pid)
    stack = list(roots)
    while stack:  # descendants
        for child in children.get(stack.pop(), []):
            if child not in keep:
                keep.add(child)
                stack.append(child)
    for pid in roots:  # ancêtres
        parent = snap[pid][1]
        while parent in snap and parent not in keep:
            keep.add(parent)
            parent = snap[parent][1]
    own = os.path.basename(sys.executable).lower()
    keep.update(pid for pid, (name, _) in snap.items() if name == own or name in CAPTURE_APPS)
    keep.update((0, 4, os.getpid()))
    return frozenset(keep)


def foreground_pid() -> int:
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


@dataclass(frozen=True)
class GameState:
    running: bool
    foreground: bool
    pids: frozenset[int]
    game: Game | None = None  # jeu détecté (celui au premier plan si plusieurs tournent)

    @property
    def label(self) -> str:
        return self.game.label if self.game else "Jeu"


def game_state(table: dict[int, str] | None = None) -> GameState:
    table = process_table() if table is None else table
    pids = frozenset(pid for pid, name in table.items() if name in TARGET_PROCESSES)
    fg = foreground_pid()
    current = fg if fg in pids else min(pids, default=0)
    return GameState(running=bool(pids), foreground=fg in pids, pids=pids,
                     game=by_process(table[current]) if current else None)


def is_target_pid(pid: int, table: dict[int, str]) -> bool:
    return table.get(pid, "") in TARGET_PROCESSES
