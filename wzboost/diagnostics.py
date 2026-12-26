"""Note du PC sur 100 et détection des causes de freeze.

La note est une estimation basée sur des règles (mémoire, réglages Windows, pilotes,
charge en arrière-plan), pas un benchmark : elle sert à repérer ce qui ralentit le PC.
"""
from __future__ import annotations

import collections
import datetime as dt
import os
import threading
import time
from dataclasses import dataclass, field

import psutil

from . import lock, winopt
from .store import APP_DIR


@dataclass
class Issue:
    penalty: int
    text: str
    fix: str


@dataclass
class PcReport:
    score: int
    specs: list[tuple[str, str]]
    issues: list[Issue] = field(default_factory=list)


def gpu_info() -> list[tuple[str, str, dt.date | None]]:
    out = winopt.run(["powershell", "-NoProfile", "-Command",
                      "Get-CimInstance Win32_VideoController | ForEach-Object { "
                      "\"$($_.Name)|$($_.DriverVersion)|$(if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') })\" }"])
    gpus = []
    for line in out.splitlines():
        parts = line.strip().split("|")
        if len(parts) == 3 and parts[0]:
            try:
                date = dt.date.fromisoformat(parts[2]) if parts[2] else None
            except ValueError:
                date = None
            gpus.append((parts[0], parts[1], date))
    return gpus


def _background_cpu(exclude: frozenset[int]) -> tuple[float, list[tuple[str, float]]]:
    """CPU utilisé hors jeu sur 1 s, et les processus les plus gourmands.
    Aucun handle n'est ouvert sur le processus du jeu."""
    table = lock.process_table()
    procs = []
    for pid, name in table.items():
        if pid in exclude or pid == 0 or name in lock.TARGET_PROCESSES:
            continue
        try:
            p = psutil.Process(pid)
            p.cpu_percent(None)
            procs.append((p, name))
        except (psutil.Error, OSError):
            pass
    time.sleep(1.0)
    ncpu = psutil.cpu_count() or 1
    usage = []
    for p, name in procs:
        try:
            usage.append((name, p.cpu_percent(None) / ncpu))
        except (psutil.Error, OSError):
            pass
    usage = [u for u in usage if u[0] not in ("system idle process", "idle", "[system process]")]
    usage.sort(key=lambda u: u[1], reverse=True)
    # Total hors jeu = somme des processus mesurés (le jeu n'en fait pas partie).
    return sum(c for _, c in usage), usage[:5]


def analyze() -> PcReport:
    issues: list[Issue] = []
    specs: list[tuple[str, str]] = []

    vm = psutil.virtual_memory()
    ram_gb = vm.total / 1024 ** 3
    specs.append(("Mémoire", f"{ram_gb:.0f} Go ({vm.percent:.0f} % utilisée)"))
    if ram_gb < 12:
        issues.append(Issue(25, f"Seulement {ram_gb:.0f} Go de RAM : les jeux récents en demandent 16 Go pour être fluides.",
                            "Ajouter de la RAM (16 Go minimum, 32 Go idéal)."))
    elif ram_gb < 15:
        issues.append(Issue(12, f"{ram_gb:.0f} Go de RAM : juste pour un jeu récent.",
                            "Fermer les applis lourdes avant de jouer, ou passer à 16/32 Go."))
    if vm.percent > 70:
        issues.append(Issue(10, f"La RAM est déjà occupée à {vm.percent:.0f} % hors jeu.",
                            "Fermer navigateurs et applis en arrière-plan (onglet Priorité)."))

    logical = psutil.cpu_count() or 0
    physical = psutil.cpu_count(logical=False) or 0
    freq = psutil.cpu_freq()
    specs.append(("Processeur", f"{physical} cœurs / {logical} threads"
                  + (f", {freq.max / 1000:.1f} GHz max" if freq and freq.max else "")))
    if logical < 8:
        issues.append(Issue(10, f"{logical} threads processeur : les jeux récents en exploitent 8 ou plus.",
                            "Fermer tout le reste pendant la partie."))

    virtual = ("virtual", "basic display", "basic render", "parsec", "remote", "meta ", "idd")
    for gpu, ver, date in gpu_info():
        if any(k in gpu.lower() for k in virtual):
            continue  # adaptateurs d'affichage virtuels : pas de vraie carte graphique
        specs.append(("Carte graphique", f"{gpu} (pilote {ver}{', ' + date.isoformat() if date else ''})"))
        if date and (dt.date.today() - date).days > 180 and "microsoft" not in gpu.lower():
            issues.append(Issue(10, f"Pilote graphique daté du {date:%d/%m/%Y} (plus de 6 mois).",
                                "Mettre à jour le pilote via NVIDIA App / AMD Adrenalin / Intel."))

    sysdrive = os.environ.get("SystemDrive", "C:") + "\\"
    du = psutil.disk_usage(sysdrive)
    free_pct = 100 - du.percent
    specs.append(("Disque système", f"{du.free / 1024 ** 3:.0f} Go libres sur {du.total / 1024 ** 3:.0f} Go"))
    if free_pct < 15:
        issues.append(Issue(10, f"Disque système presque plein ({free_pct:.0f} % libre).",
                            "Libérer de l'espace : Windows, le jeu et ses caches de shaders ont besoin de marge."))

    scheme = winopt.active_power_scheme()
    if winopt.on_battery():
        issues.append(Issue(20, "Le PC portable est sur batterie : performances bridées.",
                            "Brancher le chargeur avant de jouer."))
    if scheme == winopt.POWER_SAVER:
        issues.append(Issue(15, "Plan d'alimentation « Économie d'énergie » actif.",
                            "Activer « Performances élevées » (onglet PC)."))
    elif scheme != winopt.HIGH_PERF:
        issues.append(Issue(4, "Plan d'alimentation « Équilibré » : fréquence CPU variable.",
                            "Activer « Performances élevées » (onglet PC)."))

    tweaks = {t.id: t for t in winopt.TWEAKS}
    if not tweaks["gamedvr"].is_applied():
        issues.append(Issue(5, "Enregistrement en arrière-plan Xbox actif.", "Le désactiver (onglet PC)."))
    if not tweaks["gamemode"].is_applied():
        issues.append(Issue(3, "Mode Jeu Windows désactivé.", "L'activer (onglet PC)."))

    total, top = _background_cpu(frozenset())
    specs.append(("CPU hors jeu", f"{total:.0f} %"))
    if total > 15:
        names = ", ".join(f"{n} ({c:.0f} %)" for n, c in top[:3])
        issues.append(Issue(10, f"{total:.0f} % du processeur occupé hors jeu : {names}.",
                            "Fermer ces programmes ou les mettre dans l'onglet Priorité."))

    uptime_days = (time.time() - psutil.boot_time()) / 86400
    if uptime_days > 7:
        issues.append(Issue(3, f"PC allumé depuis {uptime_days:.0f} jours sans redémarrage.",
                            "Redémarrer (pas « Arrêter » avec le démarrage rapide) avant une session."))

    score = max(0, 100 - sum(i.penalty for i in issues))
    issues.sort(key=lambda i: i.penalty, reverse=True)
    return PcReport(score, specs, issues)


# ---------- Freezes ----------

KNOWN_CULPRITS = {
    "msmpeng.exe": "analyse antivirus Windows Defender",
    "tiworker.exe": "installation de mises à jour Windows",
    "trustedinstaller.exe": "installation de mises à jour Windows",
    "wuauclt.exe": "Windows Update",
    "searchindexer.exe": "indexation de recherche Windows",
    "onedrive.exe": "synchronisation OneDrive",
    "steam.exe": "téléchargement / mise à jour Steam",
    "battle.net.exe": "téléchargement / mise à jour Battle.net",
    "chrome.exe": "navigateur Chrome",
    "msedge.exe": "navigateur Edge",
    "firefox.exe": "navigateur Firefox",
}


@dataclass
class Sample:
    t: float
    cpu: float
    ram_pct: float
    avail_gb: float
    disk_mb_s: float


class FreezeMonitor:
    """Échantillonne la charge système toutes les 0,5 s (60 s d'historique).
    Au raccourci, analyse les 10 dernières secondes et écrit la cause probable."""

    def __init__(self) -> None:
        self.samples: collections.deque[Sample] = collections.deque(maxlen=120)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.log_path = APP_DIR / "freezes.log"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        psutil.cpu_percent(None)
        last_io = psutil.disk_io_counters()
        last_t = time.time()
        while not self._stop.wait(0.5):
            now = time.time()
            io = psutil.disk_io_counters()
            rate = 0.0
            if io and last_io:
                rate = ((io.read_bytes + io.write_bytes) - (last_io.read_bytes + last_io.write_bytes)) / max(now - last_t, 1e-3)
            vm = psutil.virtual_memory()
            self.samples.append(Sample(now, psutil.cpu_percent(None), vm.percent, vm.available / 1024 ** 3, rate / 1024 ** 2))
            last_io, last_t = io, now

    def snapshot(self) -> str:
        recent = [s for s in self.samples if s.t > time.time() - 10]
        when = dt.datetime.now().strftime("%d/%m %H:%M:%S")
        if not recent:
            return f"[{when}] Pas encore assez de mesures (attends quelques secondes après le lancement)."
        max_cpu = max(s.cpu for s in recent)
        min_avail = min(s.avail_gb for s in recent)
        max_ram = max(s.ram_pct for s in recent)
        max_disk = max(s.disk_mb_s for s in recent)
        _, top = _background_cpu(frozenset())
        causes: list[str] = []
        if max_cpu > 95:
            causes.append(f"processeur saturé ({max_cpu:.0f} %)")
        if min_avail < 1.0 or max_ram > 90:
            causes.append(f"RAM saturée ({max_ram:.0f} %, {min_avail:.1f} Go libres) : Windows écrit sur le disque")
        if max_disk > 80:
            causes.append(f"accès disque intense ({max_disk:.0f} Mo/s)")
        for name, cpu in top:
            if cpu >= 3 and name in KNOWN_CULPRITS:
                causes.append(f"{KNOWN_CULPRITS[name]} ({name}, {cpu:.0f} % CPU)")
        if not causes:
            causes.append("aucune cause côté système : probablement le jeu lui-même "
                          "(compilation des shaders, chargement de textures) ou le réseau")
        top_txt = ", ".join(f"{n} {c:.0f} %" for n, c in top[:3]) or "—"
        line = (f"[{when}] Freeze — cause probable : {' ; '.join(causes)}. "
                f"(CPU max {max_cpu:.0f} %, RAM max {max_ram:.0f} %, disque max {max_disk:.0f} Mo/s ; "
                f"top hors jeu : {top_txt})")
        try:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        return line
