"""Fonctions système de base : journal, privilèges du jeton, PowerShell, point de restauration,
BitLocker. Aucune fonction ici ne lève d'exception non gérée vers l'interface."""
from __future__ import annotations

import ctypes
import logging
import logging.handlers
import subprocess
from ctypes import wintypes

from .store import APP_DIR

APP_DIR.mkdir(parents=True, exist_ok=True)
log = logging.getLogger("wzboost")
if not log.handlers:
    _h = logging.handlers.RotatingFileHandler(APP_DIR / "wzboost.log", maxBytes=2_000_000, backupCount=3,
                                              encoding="utf-8")
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)

_NO_WINDOW = 0x08000000


def run(cmd: list[str], timeout: int = 60) -> tuple[int, str]:
    """Lance une commande sans fenêtre. Retourne (code, sortie). Ne lève jamais."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=timeout,
                           encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode != 0:
            log.warning("Commande %s -> code %s : %s", cmd, r.returncode, out.strip()[:500])
        return r.returncode, out
    except (OSError, subprocess.SubprocessError) as e:
        log.error("Commande %s impossible : %s", cmd, e)
        return -1, str(e)


def ps(script: str, timeout: int = 90) -> tuple[int, str]:
    """PowerShell non interactif, sortie en UTF-8."""
    prefix = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'; "
    return run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                prefix + script], timeout)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


# ---------- Privilèges du jeton ----------

class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", wintypes.DWORD)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", _LUID_AND_ATTRIBUTES * 1)]


_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_advapi.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
_advapi.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_TOKEN_PRIVILEGES),
                                          wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

PRIVILEGES = ("SeDebugPrivilege", "SeProfileSingleProcessPrivilege", "SeIncreaseBasePriorityPrivilege")


def enable_privileges(names=PRIVILEGES) -> dict[str, bool]:
    """Active les privilèges (déjà possédés par un administrateur mais désactivés par défaut)."""
    result: dict[str, bool] = {}
    token = wintypes.HANDLE()
    if not _advapi.OpenProcessToken(_kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)):
        log.warning("OpenProcessToken impossible (%s)", ctypes.get_last_error())
        return {n: False for n in names}
    try:
        for name in names:
            luid = _LUID()
            if not _advapi.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                result[name] = False
                continue
            tp = _TOKEN_PRIVILEGES(1, (_LUID_AND_ATTRIBUTES * 1)(_LUID_AND_ATTRIBUTES(luid, 0x2)))
            ok = _advapi.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
            err = ctypes.get_last_error()
            result[name] = bool(ok) and err == 0  # 1300 = ERROR_NOT_ALL_ASSIGNED
    finally:
        _kernel32.CloseHandle(token)
    log.info("Privilèges : %s", result)
    return result


# ---------- Point de restauration & BitLocker ----------

def create_restore_point(description: str = "WZBoost - avant optimisations") -> tuple[bool, str]:
    code, out = ps(f"Checkpoint-Computer -Description '{description}' -RestorePointType MODIFY_SETTINGS", 300)
    if code == 0:
        if "1440" in out:
            return True, "Windows a ignoré la demande : un point de restauration existe déjà dans les dernières 24 h."
        log.info("Point de restauration créé")
        return True, "Point de restauration Windows créé."
    if "disabled" in out.lower() or "désactiv" in out.lower() or "0x80042306" in out:
        return False, ("La protection du système est désactivée sur C: : aucun point de restauration possible. "
                       "Active-la dans « Créer un point de restauration » si tu veux ce filet de sécurité.")
    return False, "Point de restauration impossible : " + out.strip()[-300:]


def bitlocker_on() -> bool | None:
    code, out = ps("(Get-BitLockerVolume -MountPoint $env:SystemDrive).ProtectionStatus")
    if code != 0:
        return None
    return out.strip().splitlines()[-1].strip().lower() == "on" if out.strip() else None
