"""Services temps réel du « Mode Jeu Actif » : résolution du timer, nettoyage de la Standby List,
Game Booster (fermeture / suspension d'applis, EcoQoS et priorité basse en arrière-plan).
Tout s'arrête proprement et remet l'état d'origine quand le mode est coupé ou l'appli fermée."""
from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

import psutil

from . import lock
from .store import backup
from .syscore import log

_ntdll = ctypes.WinDLL("ntdll")
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------- Timer resolution ----------

_ntdll.NtQueryTimerResolution.argtypes = [ctypes.POINTER(wintypes.ULONG)] * 3
_ntdll.NtSetTimerResolution.argtypes = [wintypes.ULONG, wintypes.BOOLEAN, ctypes.POINTER(wintypes.ULONG)]


def query_timer() -> tuple[float, float, float]:
    """(plus grossière, plus fine, actuelle) en millisecondes."""
    coarse, fine, cur = wintypes.ULONG(), wintypes.ULONG(), wintypes.ULONG()
    _ntdll.NtQueryTimerResolution(ctypes.byref(coarse), ctypes.byref(fine), ctypes.byref(cur))
    return coarse.value / 10000, fine.value / 10000, cur.value / 10000


class TimerResolution:
    def __init__(self) -> None:
        self.active = False
        self.requested = 5000  # 0,5 ms en unités de 100 ns

    def start(self, units: int = 5000) -> float:
        _, fine, _ = query_timer()
        self.requested = max(int(units), int(round(fine * 10000)))
        cur = wintypes.ULONG()
        _ntdll.NtSetTimerResolution(self.requested, True, ctypes.byref(cur))
        self.active = True
        log.info("Timer resolution demandée %.3f ms, obtenue %.3f ms", self.requested / 10000, cur.value / 10000)
        return cur.value / 10000

    def stop(self) -> None:
        if self.active:
            cur = wintypes.ULONG()
            _ntdll.NtSetTimerResolution(self.requested, False, ctypes.byref(cur))
            self.active = False


# ---------- Standby List ----------

class _MEMLIST(ctypes.Structure):
    _fields_ = [("ZeroPageCount", ctypes.c_size_t), ("FreePageCount", ctypes.c_size_t),
                ("ModifiedPageCount", ctypes.c_size_t), ("ModifiedNoWritePageCount", ctypes.c_size_t),
                ("BadPageCount", ctypes.c_size_t), ("PageCountByPriority", ctypes.c_size_t * 8),
                ("RepurposedPagesByPriority", ctypes.c_size_t * 8), ("ModifiedPageCountPageFile", ctypes.c_size_t)]


_SystemMemoryListInformation = 0x50
_MemoryPurgeStandbyList = 4
_ntdll.NtQuerySystemInformation.argtypes = [wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
_ntdll.NtSetSystemInformation.argtypes = [wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG]
_PAGE = 4096


def memory_lists() -> tuple[float, float] | None:
    """(Standby en Mo, mémoire libre en Mo) ou None si non disponible."""
    info = _MEMLIST()
    ret = wintypes.ULONG()
    status = _ntdll.NtQuerySystemInformation(_SystemMemoryListInformation, ctypes.byref(info),
                                             ctypes.sizeof(info), ctypes.byref(ret))
    if status != 0:
        return None
    standby = sum(info.PageCountByPriority) * _PAGE / 1024 ** 2
    free = (info.FreePageCount + info.ZeroPageCount) * _PAGE / 1024 ** 2
    return standby, free


def purge_standby() -> bool:
    cmd = ctypes.c_int(_MemoryPurgeStandbyList)
    status = _ntdll.NtSetSystemInformation(_SystemMemoryListInformation, ctypes.byref(cmd), ctypes.sizeof(cmd))
    if status != 0:
        log.warning("Purge Standby List refusée (NTSTATUS 0x%08x)", status & 0xFFFFFFFF)
    return status == 0


class StandbyCleaner:
    def __init__(self) -> None:
        self.standby_limit_mb = 1024
        self.free_limit_mb = 2048
        self.purges = 0
        self.last = (0.0, 0.0)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.active:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(2.0):
            m = memory_lists()
            if m is None:
                continue
            self.last = m
            standby, free = m
            if standby > self.standby_limit_mb and free < self.free_limit_mb:
                if purge_standby():
                    self.purges += 1
                    log.info("Standby List purgée (standby %.0f Mo, libre %.0f Mo)", standby, free)


# ---------- Game Booster ----------

DEFAULT_BLACKLIST = [
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe",
    "epicgameslauncher.exe", "eadesktop.exe", "riotclientservices.exe",
    "icue.exe", "armourycrate.exe", "lghub.exe", "razer synapse 3.exe", "rzsynapse.exe", "nzxt cam.exe",
    "onedrive.exe", "ms-teams.exe", "teams.exe", "spotify.exe",
    "adobeupdateservice.exe", "adobearm.exe", "creative cloud.exe", "acrotray.exe",
    "googleupdate.exe", "microsoftedgeupdate.exe",
    "lively.exe", "wallpaper32.exe", "wallpaper64.exe", "overwolf.exe", "medal.exe",
]
DEFAULT_WHITELIST = [
    "discord.exe", "battle.net.exe", "agent.exe", "steelseriesgg.exe", "steelseriessonar.exe",
    "lghub_agent.exe", "voicemodv3.exe", "voicemod.exe", "obs64.exe", "msiafterburner.exe", "rtss.exe",
    "presentmon.exe", "wzboost.exe", "python.exe",
]
# Jamais touchés, quelle que soit la liste.
SYSTEM_SAFE = frozenset({
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
    "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "audiodg.exe", "sihost.exe", "ctfmon.exe",
    "conhost.exe", "taskhostw.exe", "runtimebroker.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "msmpeng.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "atieclxx.exe", "atiesrxx.exe", "amdfendrsr.exe", "amdrsserv.exe",
    "radeonsoftware.exe", "nvcontainer.exe", "nvdisplay.container.exe", "lsaiso.exe", "memcompression",
    "secure system", "wudfhost.exe", "dllhost.exe", "spoolsv.exe", "smartscreen.exe",
})

_kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]


class _POWER_THROTTLING(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


def _session(pid: int) -> int:
    s = wintypes.DWORD()
    return s.value if _kernel32.ProcessIdToSessionId(pid, ctypes.byref(s)) else -1


def set_ecoqos(pid: int, on: bool) -> bool:
    h = _kernel32.OpenProcess(0x0200, False, pid)  # PROCESS_SET_INFORMATION
    if not h:
        return False
    try:
        st = _POWER_THROTTLING(1, 1, 1) if on else _POWER_THROTTLING(1, 0, 0)
        return bool(_kernel32.SetProcessInformation(h, 4, ctypes.byref(st), ctypes.sizeof(st)))
    finally:
        _kernel32.CloseHandle(h)


@dataclass
class Closed:
    name: str
    exe: str


class GameBooster:
    """Pendant que le jeu tourne : applique la liste noire (fermer ou suspendre) et bride le reste
    de l'arrière-plan (priorité basse + EcoQoS). Le jeu n'est jamais ouvert ni modifié."""

    def __init__(self) -> None:
        self.blacklist: list[str] = list(DEFAULT_BLACKLIST)
        self.whitelist: list[str] = list(DEFAULT_WHITELIST)
        self.mode = "close"            # "close" | "suspend"
        self.throttle_background = True
        self.background_priority = psutil.BELOW_NORMAL_PRIORITY_CLASS
        self._protected = lock.protected_pids()  # relu avant chaque passage
        self.suspended: dict[int, str] = {}
        self.throttled: dict[int, dict] = {}
        self._recover()

    def _recover(self) -> None:
        saved = backup.get("booster_state") or {}
        table = lock.process_table()
        for pid_s, name in saved.get("suspended", {}).items():
            if table.get(int(pid_s)) == name:
                try:
                    psutil.Process(int(pid_s)).resume()
                except psutil.Error:
                    pass
        for pid_s, info in saved.get("throttled", {}).items():
            if table.get(int(pid_s)) == info["name"]:
                self._unthrottle(int(pid_s), info)
        backup.delete("booster_state")

    def _persist(self) -> None:
        if self.suspended or self.throttled:
            backup.set("booster_state", {"suspended": {str(k): v for k, v in self.suspended.items()},
                                         "throttled": {str(k): v for k, v in self.throttled.items()}})
        else:
            backup.delete("booster_state")

    def _allowed(self, pid: int, name: str) -> bool:
        # Le jeu, son lanceur et les logiciels de clip passent avant les listes : jamais fermés ni bridés.
        return name not in SYSTEM_SAFE and name not in self.whitelist and pid not in self._protected

    def boost_now(self, table: dict[int, str] | None = None) -> list[str]:
        """Applique la liste noire maintenant. Retourne un compte rendu."""
        table = table or lock.process_table()
        self._protected = lock.protected_pids()
        report, closed = [], backup.get("booster_closed") or []
        for pid, name in table.items():
            if name not in self.blacklist or not self._allowed(pid, name):
                continue
            try:
                p = psutil.Process(pid)
                if self.mode == "suspend":
                    if pid not in self.suspended:
                        p.suspend()
                        self.suspended[pid] = name
                        report.append(f"{name} suspendu")
                else:
                    exe = ""
                    try:
                        exe = p.exe()
                    except psutil.Error:
                        pass
                    p.terminate()
                    if exe and exe not in [c["exe"] for c in closed]:
                        closed.append({"name": name, "exe": exe})
                    report.append(f"{name} fermé")
            except psutil.NoSuchProcess:
                continue
            except (psutil.Error, OSError) as e:
                report.append(f"{name} : {e}")
        backup.set("booster_closed", closed)
        self._persist()
        for line in report:
            log.info("Booster : %s", line)
        return report

    def throttle(self, table: dict[int, str]) -> None:
        if not self.throttle_background:
            return
        self._protected = lock.protected_pids()
        my_session = _session(os.getpid())
        changed = False
        for pid, name in table.items():
            if pid in self.throttled or pid in self.suspended or not self._allowed(pid, name):
                continue
            if _session(pid) != my_session:  # services système : pas touchés
                continue
            try:
                p = psutil.Process(pid)
                info = {"name": name, "priority": p.nice()}
                if info["priority"] in (psutil.HIGH_PRIORITY_CLASS, psutil.REALTIME_PRIORITY_CLASS):
                    continue
                p.nice(self.background_priority)
                info["ecoqos"] = set_ecoqos(pid, True)
                self.throttled[pid] = info
                changed = True
            except (psutil.Error, OSError):
                continue
        for pid in [p for p in self.throttled if p not in table]:
            del self.throttled[pid]
            changed = True
        if changed:
            self._persist()

    @staticmethod
    def _unthrottle(pid: int, info: dict) -> None:
        try:
            psutil.Process(pid).nice(info["priority"])
        except (psutil.Error, OSError):
            pass
        if info.get("ecoqos"):
            set_ecoqos(pid, False)

    def release(self) -> None:
        for pid, name in list(self.suspended.items()):
            try:
                psutil.Process(pid).resume()
            except psutil.Error:
                pass
        for pid, info in list(self.throttled.items()):
            self._unthrottle(pid, info)
        if self.suspended or self.throttled:
            log.info("Booster : %d reprises, %d priorités restaurées", len(self.suspended), len(self.throttled))
        self.suspended.clear()
        self.throttled.clear()
        self._persist()

    @staticmethod
    def relaunch_closed() -> list[str]:
        """Relance les applis fermées SANS droits administrateur (via l'Explorateur)."""
        closed = backup.get("booster_closed") or []
        done = []
        for c in closed:
            if os.path.exists(c["exe"]):
                try:
                    subprocess.Popen(["explorer.exe", c["exe"]], creationflags=0x08000000)
                    done.append(c["name"])
                except OSError:
                    pass
        backup.delete("booster_closed")
        return done
