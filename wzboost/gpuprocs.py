"""Utilisation de la carte graphique par programme (compteurs Windows, comme le Gestionnaire
des tâches) et fermeture des programmes gourmands. Le jeu et les processus système
sont protégés et ne sont jamais fermés."""
from __future__ import annotations

import ctypes
import os
import re
import time
from collections import defaultdict
from ctypes import wintypes
from dataclasses import dataclass

import psutil

from . import lock

_pdh = ctypes.WinDLL("pdh")
_PDH_FMT_DOUBLE = 0x00000200
_PDH_MORE_DATA = 0x800007D2


class _FMT_VALUE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _FMT_ITEM(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _FMT_VALUE)]


_pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]
_pdh.PdhAddEnglishCounterW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]
_pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
_pdh.PdhGetFormattedCounterArrayW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_pdh.PdhCloseQuery.argtypes = [wintypes.HANDLE]
for _f in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):
    getattr(_pdh, _f).restype = wintypes.DWORD

_INSTANCE = re.compile(r"pid_(\d+)_.*engtype_(.+)$", re.I)

# Jamais fermés : système, pilote graphique, son, bureau, le jeu et WZBoost.
PROTECTED = frozenset({
    "system", "registry", "idle", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
    "lsass.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "audiodg.exe", "sihost.exe",
    "ctfmon.exe", "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe",
    "runtimebroker.exe", "taskhostw.exe", "conhost.exe", "msmpeng.exe", "securityhealthservice.exe",
    "atieclxx.exe", "atiesrxx.exe", "amdfendrsr.exe", "amdrsserv.exe", "radeonsoftware.exe",
    "nvcontainer.exe", "nvdisplay.container.exe", "igfxem.exe", "wzboost.exe", "python.exe", "pythonw.exe",
    "presentmon.exe", "discord.exe",
})


@dataclass
class GpuProc:
    pid: int
    name: str
    gpu: float  # % d'utilisation du moteur le plus chargé
    protected: bool


def sample_gpu(seconds: float = 1.0) -> list[GpuProc]:
    query = wintypes.HANDLE()
    if _pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
        raise RuntimeError("Compteurs GPU indisponibles.")
    try:
        counter = wintypes.HANDLE()
        if _pdh.PdhAddEnglishCounterW(query, r"\GPU Engine(*)\Utilization Percentage", 0, ctypes.byref(counter)) != 0:
            raise RuntimeError("Compteur « GPU Engine » introuvable (pilote graphique trop ancien ?).")
        _pdh.PdhCollectQueryData(query)
        time.sleep(seconds)
        _pdh.PdhCollectQueryData(query)
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        rc = _pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if rc != _PDH_MORE_DATA:
            return []
        buf = ctypes.create_string_buffer(size.value)
        if _pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_FMT_ITEM))
        per_engine: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for i in range(count.value):
            m = _INSTANCE.search(items[i].szName or "")
            if m and items[i].FmtValue.CStatus in (0, 1):
                per_engine[int(m.group(1))][m.group(2)] += items[i].FmtValue.doubleValue
    finally:
        _pdh.PdhCloseQuery(query)
    table = lock.process_table()
    me = os.getpid()
    out = []
    for pid, engines in per_engine.items():
        usage = max(engines.values()) if engines else 0.0
        if usage < 0.1 or pid not in table:
            continue
        name = table[pid]
        prot = name in PROTECTED or name in lock.TARGET_PROCESSES or lock.is_capture_app(name) or pid in (me, 0, 4)
        out.append(GpuProc(pid, name, min(usage, 100.0), prot))
    out.sort(key=lambda p: p.gpu, reverse=True)
    return out


def close_process(pid: int) -> str:
    table = lock.process_table()
    name = table.get(pid, "")
    if (not name or name in PROTECTED or name in lock.TARGET_PROCESSES or lock.is_capture_app(name)
            or pid == os.getpid()):
        return f"{name or pid} : protégé, non fermé."
    try:
        p = psutil.Process(pid)
        p.terminate()
        try:
            p.wait(3)
        except psutil.TimeoutExpired:
            p.kill()
        return f"{name} fermé."
    except psutil.NoSuchProcess:
        return f"{name} déjà fermé."
    except (psutil.Error, OSError) as e:
        return f"{name} : impossible de le fermer ({e})."
