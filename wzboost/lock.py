"""Verrou Warzone et détection du jeu.

Les noms de processus autorisés sont figés ici, dans le code. Aucune option de
l'interface, aucun fichier de configuration ni argument de ligne de commande ne
les modifie : une fois compilé, l'exécutable ne s'active que pour ces processus.

La détection n'ouvre AUCUN handle sur le processus du jeu : elle lit la liste
des processus via un instantané système (CreateToolhelp32Snapshot) et l'identifiant
de la fenêtre au premier plan. Le jeu n'est ni lu, ni modifié, ni injecté.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

# Processus de Call of Duty HQ (Warzone). Vérifié : cod.exe.
TARGET_PROCESSES: frozenset[str] = frozenset({"cod.exe"})

# Logiciels de clip / capture que WZBoost ne ferme, ne suspend et ne bride JAMAIS, quelles que soient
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


def process_table() -> dict[int, str]:
    """Retourne {pid: nom_en_minuscules} pour tous les processus, sans ouvrir de handle."""
    table: dict[int, str] = {}
    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE:
        return table
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            table[int(entry.th32ProcessID)] = entry.szExeFile.lower()
            ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return table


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


def game_state(table: dict[int, str] | None = None) -> GameState:
    table = process_table() if table is None else table
    pids = frozenset(pid for pid, name in table.items() if name in TARGET_PROCESSES)
    return GameState(running=bool(pids), foreground=foreground_pid() in pids, pids=pids)


def is_target_pid(pid: int, table: dict[int, str]) -> bool:
    return table.get(pid, "") in TARGET_PROCESSES
