"""Catalogue des optimisations « Ultra-Low Input Lag » et moteur d'application / restauration.

Chaque réglage est une liste d'actions atomiques (actions.py). Avant toute modification, l'état
d'origine exact de chaque action est écrit dans backup_state.json ; « Tout restaurer » relit ce
fichier (même si le catalogue change entre deux versions).
"""
from __future__ import annotations

import winreg
from dataclasses import dataclass, field
from typing import Callable

from . import actions as A
from .games import LMB, VODKA
from .store import JsonStore
from .syscore import log, ps

state_store = JsonStore("backup_state.json")

SAFE, ADV, EXPERT, DANGER = "Sûr", "Avancé", "Expert", "Danger"
RISK_ORDER = [SAFE, ADV, EXPERT, DANGER]

CAT_A = "A · Arrière-plan & debloat"
CAT_B = "B · Services, tâches & ETW"
CAT_C = "C · Noyau, CPU, mémoire & alim"
CAT_E = "E · GPU, affichage & DWM"
CAT_F = "F · Périphériques & audio"
CAT_G = "G · Stockage & NTFS"
CAT_H = "H · Réseau (optionnel)"
CATEGORIES = [CAT_A, CAT_B, CAT_C, CAT_E, CAT_F, CAT_G, CAT_H]


@dataclass
class UTweak:
    id: str
    category: str
    label: str
    description: str
    risk: str
    build: Callable[[str | None], list[A.Action]]
    options: dict[str, str] | None = None   # libellé affiché -> clé d'option
    default: str | None = None
    reboot: bool = False
    in_profiles: bool = True
    irreversible: bool = False
    actions_cache: dict = field(default_factory=dict)

    def actions(self, option: str | None = None) -> list[A.Action]:
        opt = option if option is not None else self.default
        if opt not in self.actions_cache:
            self.actions_cache[opt] = self.build(opt)
        return self.actions_cache[opt]


# ---------- Moteur ----------

def applied_option(t: UTweak) -> str | None:
    rec = state_store.get(f"t:{t.id}")
    return rec.get("option") if rec else None


def is_backed_up(t: UTweak) -> bool:
    return f"t:{t.id}" in state_store


def state(t: UTweak, option: str | None = None) -> str:
    """'on', 'off', 'partial' ou 'na'."""
    opt = option if option is not None else (applied_option(t) or t.default)
    results = []
    for a in t.actions(opt):
        try:
            results.append(a.check())
        except Exception as e:  # noqa: BLE001
            log.warning("check %s : %s", a.describe(), e)
            results.append(None)
    known = [r for r in results if r is not None]
    if not known:
        return "na"
    if all(known):
        return "on"
    return "partial" if any(known) else "off"


def apply(t: UTweak, option: str | None = None) -> list[str]:
    opt = option if option is not None else t.default
    errors: list[str] = []
    rec = state_store.get(f"t:{t.id}")
    if rec and rec.get("option") != opt:
        errors += revert(t)
        rec = None
    acts = t.actions(opt)
    if rec is None:
        records = []
        for a in acts:
            try:
                records.append(a.capture())
            except Exception as e:  # noqa: BLE001
                log.error("capture %s : %s", a.describe(), e)
                errors.append(f"Sauvegarde impossible ({a.describe()}) : {e}")
                return errors  # jamais de modification sans sauvegarde
        state_store.set(f"t:{t.id}", {"option": opt, "label": t.label, "records": records})
    for a in acts:
        try:
            a.apply()
            log.info("Appliqué : %s", a.describe())
        except Exception as e:  # noqa: BLE001
            log.error("apply %s : %s", a.describe(), e)
            errors.append(str(e))
        A.invalidate()
    return errors


def revert_key(key: str) -> list[str]:
    rec = state_store.get(key)
    if not rec:
        return []
    errors = []
    for r in reversed(rec["records"]):
        try:
            A.restore_record(r)
        except Exception as e:  # noqa: BLE001
            log.error("restore %s : %s", r, e)
            errors.append(str(e))
    state_store.delete(key)
    A.invalidate()
    log.info("Restauré : %s", rec.get("label", key))
    return errors


def revert(t: UTweak) -> list[str]:
    return revert_key(f"t:{t.id}")


def revert_all() -> tuple[int, list[str]]:
    keys = [k for k in state_store.keys() if k.startswith("t:")]
    errors: list[str] = []
    for k in keys:
        errors += revert_key(k)
    return len(keys), errors


# ---------- Détection dynamique ----------

GPU_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


def gpu_class_keys() -> list[tuple[str, str]]:
    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, GPU_CLASS) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                if not sub.isdigit():
                    continue
                desc = A.reg_get("HKLM", rf"{GPU_CLASS}\{sub}", "DriverDesc")
                if desc:
                    out.append((rf"{GPU_CLASS}\{sub}", str(desc[0])))
    except OSError:
        pass
    return out


def vendor_keys(vendor: str) -> list[str]:
    words = {"amd": ("amd", "radeon"), "nvidia": ("nvidia", "geforce")}[vendor]
    return [p for p, d in gpu_class_keys() if any(w in d.lower() for w in words)]


def device_param_paths(roots=("USB", "HID")) -> list[str]:
    paths = []
    for root in roots:
        base = rf"SYSTEM\CurrentControlSet\Enum\{root}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    dev = winreg.EnumKey(k, i)
                    with winreg.OpenKey(k, dev) as dk:
                        for j in range(winreg.QueryInfoKey(dk)[0]):
                            p = rf"{base}\{dev}\{winreg.EnumKey(dk, j)}\Device Parameters"
                            if A.reg_key_exists("HKLM", p):
                                paths.append(p)
        except OSError:
            continue
    return paths


_net_cache: dict = {}


def active_nic() -> tuple[str, str] | None:
    """(nom de la carte, GUID d'interface) de la carte qui porte la route par défaut."""
    if "nic" not in _net_cache:
        code, out = ps("$r = Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric | Select-Object -First 1; "
                       "$a = Get-NetAdapter -InterfaceIndex $r.InterfaceIndex; \"$($a.Name)|$($a.InterfaceGuid)\"")
        line = out.strip().splitlines()[-1] if code == 0 and out.strip() else ""
        _net_cache["nic"] = tuple(line.split("|")) if "|" in line else None
    return _net_cache["nic"]


def audio_render_fx_paths() -> list[str]:
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                dev = winreg.EnumKey(k, i)
                st = A.reg_get("HKLM", rf"{base}\{dev}", "DeviceState")
                if st and st[0] == 1:
                    out.append(rf"{base}\{dev}\FxProperties")
    except OSError:
        pass
    return out


UPDATER_PATTERN = "GoogleUpdate|MicrosoftEdgeUpdate|Adobe|Opera.*(Update|scheduled)|Brave.*Update|CCleaner|Avast.*Update"


def updater_tasks() -> list[str]:
    if "tasks" not in _net_cache:
        code, out = ps(f"Get-ScheduledTask | Where-Object {{ $_.TaskName -match '{UPDATER_PATTERN}' }} | "
                       "ForEach-Object { $_.TaskPath + $_.TaskName }")
        _net_cache["tasks"] = [l.strip() for l in out.splitlines() if l.strip().startswith("\\")] if code == 0 else []
    return _net_cache["tasks"]


# ---------- Constantes ----------

SUB_PROC = "54533251-82be-4824-96c1-47b60b740d00"
SUB_USB = "2a737441-1930-4402-8d77-b2bebba308a3"
SUB_PCIE = "501a4d13-42af-4429-9fd1-a8218c268e20"
SUB_DISK = "0012ee47-9041-4b5d-9b77-535fba8b1442"
IFEO = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
MMCSS = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
MEM = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"
FS = r"SYSTEM\CurrentControlSet\Control\FileSystem"


def R(root, path, name, value, vtype="DWORD", require_key=False):
    return A.Reg(root, path, name, value, vtype, require_key)


def fixed(*acts):
    return lambda _opt: list(acts)


# ---------- Catalogue ----------

def build_catalog() -> list[UTweak]:
    T: list[UTweak] = []
    add = T.append

    # A · Arrière-plan & debloat
    add(UTweak("bg_apps", CAT_A, "Bloquer les applis Windows en arrière-plan",
               "Empêche les applis du Store de tourner en fond (les notifications de ces applis peuvent s'arrêter).",
               ADV, fixed(R("HKCU", r"Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications",
                            "GlobalUserDisabled", 1),
                          R("HKLM", r"SOFTWARE\Policies\Microsoft\Windows\AppPrivacy", "LetAppsRunInBackground", 2))))
    tasks = updater_tasks()
    if tasks:
        add(UTweak("updater_tasks", CAT_A, f"Désactiver les tâches des updaters ({len(tasks)})",
                   "Tâches planifiées de mise à jour (Google, Edge, Adobe, Opera…) : " +
                   ", ".join(t.rsplit("\\", 1)[-1] for t in tasks[:6]) + ("…" if len(tasks) > 6 else ""),
                   SAFE, fixed(*[A.Task(t) for t in tasks])))
    for pid, pkg, name in [
        ("dbl_gamebar", "Microsoft.XboxGamingOverlay", "Xbox Game Bar"),
        ("dbl_cortana", "Microsoft.549981C3F5F10", "Cortana"),
        ("dbl_widgets", "MicrosoftWindows.Client.WebExperience", "Widgets"),
        ("dbl_news", "Microsoft.BingNews", "Actualités (BingNews)"),
        ("dbl_weather", "Microsoft.BingWeather", "Météo (BingWeather)"),
        ("dbl_gethelp", "Microsoft.GetHelp", "Obtenir de l'aide"),
        ("dbl_solitaire", "Microsoft.MicrosoftSolitaireCollection", "Solitaire"),
        ("dbl_feedback", "Microsoft.WindowsFeedbackHub", "Hub de commentaires"),
        ("dbl_phonelink", "Microsoft.YourPhone", "Mobile connecté (Phone Link)"),
        ("dbl_copilot", "Microsoft.Copilot", "Copilot"),
    ]:
        add(UTweak(pid, CAT_A, f"Supprimer : {name}",
                   f"Désinstalle l'appli {pkg} pour ton compte. Irréversible ici : réinstallation via le Microsoft Store.",
                   ADV, fixed(A.Appx(pkg)), in_profiles=False, irreversible=True))

    # B · Services, tâches & ETW
    svc = [("svc_telemetry", "Télémétrie (DiagTrack, dmwappushservice)", [("DiagTrack", "disabled"), ("dmwappushservice", "disabled")], SAFE, True, ""),
           ("svc_sysmain", "SysMain (préchargement)", [("SysMain", "demand")], ADV, True, "Inutile sur SSD ; sur disque dur, les applis peuvent démarrer plus lentement."),
           ("svc_wsearch", "Windows Search (indexation)", [("WSearch", "demand")], ADV, True, "La recherche du menu Démarrer devient plus lente."),
           ("svc_wer", "Rapport d'erreurs Windows", [("WerSvc", "demand")], SAFE, True, ""),
           ("svc_maps", "Cartes téléchargées", [("MapsBroker", "disabled")], SAFE, True, ""),
           ("svc_fax", "Fax", [("Fax", "disabled")], SAFE, True, ""),
           ("svc_dosvc", "Optimisation de la distribution", [("DoSvc", "demand")], ADV, True, "Windows Update / Store téléchargent sans partage pair-à-pair."),
           ("svc_diag", "Diagnostics (DPS, WdiServiceHost, WdiSystemHost)", [("DPS", "demand"), ("WdiServiceHost", "demand"), ("WdiSystemHost", "demand")], ADV, True, "Les outils de dépannage Windows ne détectent plus certains problèmes automatiquement."),
           ("svc_pca", "Assistant compatibilité des programmes", [("PcaSvc", "demand")], ADV, True, ""),
           ("svc_spooler", "Spouleur d'impression", [("Spooler", "demand")], ADV, False, "Décoché par défaut : nécessaire pour imprimer."),
           ("svc_remotereg", "Registre à distance", [("RemoteRegistry", "disabled")], SAFE, True, ""),
           ("svc_retaildemo", "Mode démo magasin", [("RetailDemo", "disabled")], SAFE, True, ""),
           ("svc_wisvc", "Windows Insider (wisvc)", [("wisvc", "demand")], ADV, False,
            "ATTENTION : sur une build Windows Insider, ce service gère les mises à jour Insider. Jamais inclus "
            "dans un profil.")]
    for sid, label, items, risk, prof, note in svc:
        add(UTweak(sid, CAT_B, f"Service : {label}",
                   ("Passe en " + " / ".join("Manuel" if s == "demand" else "Désactivé" for _, s in items) + ". " + note).strip(),
                   risk, fixed(*[A.Service(n, s) for n, s in items]), reboot=True, in_profiles=prof))
    add(UTweak("tasks_telemetry", CAT_B, "Tâches planifiées de télémétrie",
               "Compatibility Appraiser, ProgramDataUpdater, Consolidator, UsbCeip, DiskDiagnosticDataCollector, "
               "QueueReporting, Autochk Proxy.", SAFE,
               fixed(*[A.Task(t) for t in (
                   r"\Microsoft\Windows\Application Experience\Microsoft Compatibility Appraiser",
                   r"\Microsoft\Windows\Application Experience\ProgramDataUpdater",
                   r"\Microsoft\Windows\Customer Experience Improvement Program\Consolidator",
                   r"\Microsoft\Windows\Customer Experience Improvement Program\UsbCeip",
                   r"\Microsoft\Windows\DiskDiagnostic\Microsoft-Windows-DiskDiagnosticDataCollector",
                   r"\Microsoft\Windows\Windows Error Reporting\QueueReporting",
                   r"\Microsoft\Windows\Autochk\Proxy")])))
    wmi = r"SYSTEM\CurrentControlSet\Control\WMI\Autologger"
    loggers = ["DiagLog", "Diagtrack-Listener", "SQMLogger", "ReadyBoot", "WiFiSession", "CloudExperienceHostOobe",
               "DataMarket", "LwtNetLog", "NtfsLog"]
    add(UTweak("etw_loggers", CAT_B, "Sessions ETW AutoLogger de télémétrie",
               "Start = 0 sur " + ", ".join(loggers) + ". Gain non démontré par des mesures publiques.",
               EXPERT, fixed(*[R("HKLM", rf"{wmi}\{n}", "Start", 0, require_key=True) for n in loggers]), reboot=True))
    add(UTweak("etw_defender", CAT_B, "ETW : DefenderApiLogger",
               "Coupe la journalisation d'API de Microsoft Defender : moins de traces en cas d'attaque.", DANGER,
               fixed(R("HKLM", rf"{wmi}\DefenderApiLogger", "Start", 0, require_key=True)), reboot=True, in_profiles=False))

    # C · Noyau, CPU, mémoire & alimentation
    add(UTweak("pwr_ultimate", CAT_C, "Plan « Performances optimales » (Ultimate)",
               "Duplique et active le plan caché Ultimate Performance. Consommation plus élevée.", ADV,
               fixed(A.Scheme())))
    add(UTweak("pwr_coreparking", CAT_C, "Core Parking désactivé",
               "Tous les cœurs restent disponibles (minimum de cœurs non parqués = 100 %).", ADV,
               fixed(A.Power(SUB_PROC, "0cc5b647-c1df-4637-891a-dec35c318583", 100, "Core parking"))))
    add(UTweak("pwr_minstate", CAT_C, "État minimal du processeur 100 %",
               "Le CPU ne descend plus en fréquence basse sur secteur.", ADV,
               fixed(A.Power(SUB_PROC, "893dee8e-2bef-41e0-89c6-b55d0929964c", 100, "État min CPU"))))
    add(UTweak("pwr_usb", CAT_C, "Suspension sélective USB désactivée", "Ports USB jamais mis en veille.", SAFE,
               fixed(A.Power(SUB_USB, "48e6b7a6-50f5-4782-a5d4-53bb8f07e226", 0, "USB selective suspend"))))
    add(UTweak("pwr_aspm", CAT_C, "PCIe Link State Power Management désactivé",
               "Les liens PCIe (GPU, NVMe) restent en pleine puissance.", SAFE,
               fixed(A.Power(SUB_PCIE, "ee12f906-d277-404b-b6da-e5fa1a576df5", 0, "ASPM"))))
    add(UTweak("pwr_idlethresh", CAT_C, "Seuils de mise en veille des cœurs (promote/demote = 100)",
               "Les cœurs entrent moins vite dans les états de veille profonds.", EXPERT,
               fixed(A.Power(SUB_PROC, "7b224883-b3cc-4d79-819f-8374152cbe7c", 100, "Idle promote"),
                     A.Power(SUB_PROC, "4b92d758-5a24-4851-a470-815d78aee119", 100, "Idle demote"))))
    add(UTweak("pwr_idledisable", CAT_C, "Désactiver la mise en veille du CPU (CPU Idle)",
               "Le processeur ne se repose jamais : chauffe et consommation fortes. Sur Ryzen, la marge thermique "
               "perdue peut RÉDUIRE le boost et donc les FPS. Jamais inclus dans un profil.", DANGER,
               fixed(A.Power(SUB_PROC, "5d76a2ca-e8c0-402f-a133-2158492d58ad", 1, "Idle disable")), in_profiles=False))
    add(UTweak("prio_sep", CAT_C, "Win32PrioritySeparation",
               "Répartition du temps CPU entre premier plan et arrière-plan.", ADV,
               lambda opt: [R("HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation",
                              int(opt, 16))],
               options={"0x26 (38) court, fixe, boost premier plan — recommandé": "0x26", "0x2A (42)": "0x2a",
                        "0x16 (22)": "0x16", "0x28 (40)": "0x28", "0x02 (défaut Windows)": "0x02"}, default="0x26"))
    add(UTweak("mmcss", CAT_C, "MMCSS : profil Jeux prioritaire",
               "SystemResponsiveness, NetworkThrottlingIndex = 0xffffffff, tâche « Games » : GPU Priority 8, "
               "Priority 6, Scheduling Category High, SFIO High, Clock Rate 10000, Affinity 0.", ADV,
               lambda opt: [R("HKLM", MMCSS, "SystemResponsiveness", int(opt)),
                            R("HKLM", MMCSS, "NetworkThrottlingIndex", 0xFFFFFFFF),
                            R("HKLM", rf"{MMCSS}\Tasks\Games", "GPU Priority", 8),
                            R("HKLM", rf"{MMCSS}\Tasks\Games", "Priority", 6),
                            R("HKLM", rf"{MMCSS}\Tasks\Games", "Scheduling Category", "High", "SZ"),
                            R("HKLM", rf"{MMCSS}\Tasks\Games", "SFIO Priority", "High", "SZ"),
                            R("HKLM", rf"{MMCSS}\Tasks\Games", "Clock Rate", 10000),
                            R("HKLM", rf"{MMCSS}\Tasks\Games", "Affinity", 0)],
               options={"SystemResponsiveness = 10": "10", "SystemResponsiveness = 0": "0"}, default="10"))
    for game in (VODKA, LMB):
        exes = sorted(game.processes)
        add(UTweak(f"ifeo_{game.key}", CAT_C, f"{game.label} en priorité haute (IFEO)",
                   f"Windows lance {' et '.join(exes)} directement en priorité Haute (CpuPriorityClass = 3), au prochain "
                   "démarrage du jeu. L'application n'ouvre jamais le processus du jeu.", ADV,
                   fixed(*[R("HKLM", rf"{IFEO}\{exe}\PerfOptions", "CpuPriorityClass", 3) for exe in exes])))
    add(UTweak("ifeo_game", CAT_C, "Warzone en priorité haute (IFEO)",
               "Windows lance cod.exe directement en priorité Haute (CpuPriorityClass = 3). L'application n'ouvre "
               "jamais le processus du jeu.", ADV,
               fixed(R("HKLM", rf"{IFEO}\cod.exe\PerfOptions", "CpuPriorityClass", 3))))
    add(UTweak("ifeo_csrss", CAT_C, "csrss.exe en priorité haute (IFEO)",
               "CpuPriorityClass = 3 (Haute). Note : 4 = Temps réel, et IoPriority « High » est ignoré par IFEO.",
               EXPERT, fixed(R("HKLM", rf"{IFEO}\csrss.exe\PerfOptions", "CpuPriorityClass", 3)), reboot=True))
    add(UTweak("mem_kernel", CAT_C, "Noyau gardé en RAM (DisablePagingExecutive)",
               "DisablePagingExecutive = 1, LargeSystemCache = 0.", EXPERT,
               fixed(R("HKLM", MEM, "DisablePagingExecutive", 1), R("HKLM", MEM, "LargeSystemCache", 0)), reboot=True))
    add(UTweak("mem_mitigations", CAT_C, "Désactiver les protections Spectre / Meltdown",
               "FeatureSettingsOverride = 3 et Mask = 3. Rend le PC vulnérable à des attaques par canal auxiliaire "
               "(un site ou programme malveillant pourrait lire la mémoire).", DANGER,
               fixed(R("HKLM", MEM, "FeatureSettingsOverride", 3), R("HKLM", MEM, "FeatureSettingsOverrideMask", 3)),
               reboot=True))
    add(UTweak("timer_global", CAT_C, "Résolution du timer globale (Windows 11)",
               "GlobalTimerResolutionRequests = 1 : une demande de résolution du timer s'applique à tout le système "
               "(nécessaire pour le daemon « Timer 0,5 ms »).", EXPERT,
               fixed(R("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel",
                       "GlobalTimerResolutionRequests", 1)), reboot=True))
    add(UTweak("bcd_dynamictick", CAT_C, "bcdedit : disabledynamictick yes",
               "Désactive le tick dynamique du noyau.", EXPERT, fixed(A.Bcd("disabledynamictick", "Yes")), reboot=True))
    add(UTweak("bcd_platformclock", CAT_C, "bcdedit : supprimer useplatformclock (pas de HPET forcé)",
               "Retire le forçage du HPET s'il existe.", EXPERT, fixed(A.Bcd("useplatformclock", None)), reboot=True))
    add(UTweak("bcd_tscsync", CAT_C, "bcdedit : tscsyncpolicy enhanced", "Synchronisation TSC renforcée.", EXPERT,
               fixed(A.Bcd("tscsyncpolicy", "Enhanced")), reboot=True))
    add(UTweak("bcd_platformtick", CAT_C, "bcdedit : useplatformtick yes",
               "Optionnel. Des joueurs rapportent PLUS d'input lag avec ce réglage : à tester, jamais dans un profil.",
               EXPERT, fixed(A.Bcd("useplatformtick", "Yes")), reboot=True, in_profiles=False))
    add(UTweak("bcd_nx_optin", CAT_C, "bcdedit : nx OptIn", "Valeur par défaut de Windows 11 (DEP pour le système).",
               EXPERT, fixed(A.Bcd("nx", "OptIn")), reboot=True))
    add(UTweak("bcd_nx_off", CAT_C, "bcdedit : nx AlwaysOff",
               "Désactive complètement la protection DEP : faille de sécurité majeure, certains anti-triches et DRM "
               "peuvent refuser de fonctionner.", DANGER, fixed(A.Bcd("nx", "AlwaysOff")), reboot=True, in_profiles=False))
    add(UTweak("vbs_off", CAT_C, "Désactiver VBS et HVCI",
               "EnableVirtualizationBasedSecurity = 0 et HVCI Enabled = 0. Gain CPU, mais une couche de sécurité "
               "Windows en moins. Sans effet si VBS est verrouillé par l'UEFI ou une stratégie.", DANGER,
               fixed(R("HKLM", r"SYSTEM\CurrentControlSet\Control\DeviceGuard", "EnableVirtualizationBasedSecurity", 0),
                     R("HKLM", r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity",
                       "Enabled", 0)), reboot=True))

    # E · GPU, affichage & DWM
    gcs = r"System\GameConfigStore"
    add(UTweak("gamedvr_fse", CAT_E, "Game DVR off + comportement plein écran (FSE)",
               "GameDVR_Enabled = 0, AllowGameDVR = 0, AppCaptureEnabled = 0, FSEBehaviorMode = 2, "
               "HonorUserFSEBehaviorMode = 1, DXGIHonorFSEWindowsCompatible = 1.", ADV,
               fixed(R("HKCU", gcs, "GameDVR_Enabled", 0), R("HKCU", gcs, "GameDVR_FSEBehaviorMode", 2),
                     R("HKCU", gcs, "GameDVR_HonorUserFSEBehaviorMode", 1),
                     R("HKCU", gcs, "GameDVR_DXGIHonorFSEWindowsCompatible", 1),
                     R("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0),
                     R("HKLM", r"SOFTWARE\Policies\Microsoft\Windows\GameDVR", "AllowGameDVR", 0))))
    add(UTweak("gamemode_on", CAT_E, "Mode Jeu Windows activé", "AutoGameModeEnabled = 1.", SAFE,
               fixed(R("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1))))
    add(UTweak("hags_sel", CAT_E, "Planification GPU matérielle (HAGS)", "HwSchMode.", ADV,
               lambda opt: [R("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", int(opt))],
               options={"Activée (2)": "2", "Désactivée (1)": "1"}, default="2", reboot=True))
    add(UTweak("mpo_off", CAT_E, "Désactiver le MPO", "OverlayTestMode = 5 (utile surtout contre le scintillement).",
               ADV, fixed(R("HKLM", r"SOFTWARE\Microsoft\Windows\Dwm", "OverlayTestMode", 5)), reboot=True))
    amd = vendor_keys("amd")
    if amd:
        add(UTweak("amd_ulps", CAT_E, "AMD : ULPS désactivé", "EnableUlps = 0, EnableUlps_NA = \"0\" (surtout utile "
                   "en multi-GPU).", ADV,
                   fixed(*[a for p in amd for a in (R("HKLM", p, "EnableUlps", 0), R("HKLM", p, "EnableUlps_NA", "0", "SZ"))]),
                   reboot=True))
        add(UTweak("amd_stutter", CAT_E, "AMD : StutterMode = 0, KMD_EnableInternalLargePage = 2",
                   "Désactive l'auto-rafraîchissement mémoire au repos (consommation au repos plus élevée).", EXPERT,
                   fixed(*[a for p in amd for a in (R("HKLM", p, "StutterMode", 0),
                                                     R("HKLM", p, "KMD_EnableInternalLargePage", 2))]), reboot=True))
        add(UTweak("amd_thermal", CAT_E, "AMD : bridage thermique automatique désactivé",
                   "PP_ThermalAutoThrottlingEnable = 0. Risque de surchauffe : la carte garde ses protections matérielles "
                   "d'urgence mais peut fonctionner plus chaude. Jamais dans un profil.", DANGER,
                   fixed(*[R("HKLM", p, "PP_ThermalAutoThrottlingEnable", 0) for p in amd]), reboot=True,
                   in_profiles=False))
    nv = vendor_keys("nvidia")
    if nv:
        add(UTweak("nv_telemetry", CAT_E, "NVIDIA : télémétrie désactivée", "Service NvTelemetryContainer désactivé.",
                   SAFE, fixed(A.Service("NvTelemetryContainer", "disabled")), reboot=True))
        add(UTweak("nv_pstate", CAT_E, "NVIDIA : P-State dynamique désactivé",
                   "DisableDynamicPstate = 1 : GPU bloqué en fréquence haute (chauffe et conso au repos).", EXPERT,
                   fixed(*[R("HKLM", p, "DisableDynamicPstate", 1) for p in nv]), reboot=True))
        add(UTweak("nv_hdcp", CAT_E, "NVIDIA : HDCP désactivé", "RMHdcpKeyglobZero = 1 : Netflix et contenus protégés "
                   "peuvent ne plus fonctionner.", EXPERT, fixed(*[R("HKLM", p, "RMHdcpKeyglobZero", 1) for p in nv]),
                   reboot=True))
    add(UTweak("visual_fx", CAT_E, "Transparence et animations désactivées", "EnableTransparency = 0, MinAnimate = 0.",
               SAFE, fixed(R("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "EnableTransparency", 0),
                           R("HKCU", r"Control Panel\Desktop\WindowMetrics", "MinAnimate", "0", "SZ"))))

    # F · Périphériques & audio
    add(UTweak("mouse_11", CAT_F, "Souris 1:1 (registre)", "MouseSpeed = 0, MouseThreshold1 = 0, MouseThreshold2 = 0.",
               SAFE, fixed(R("HKCU", r"Control Panel\Mouse", "MouseSpeed", "0", "SZ"),
                           R("HKCU", r"Control Panel\Mouse", "MouseThreshold1", "0", "SZ"),
                           R("HKCU", r"Control Panel\Mouse", "MouseThreshold2", "0", "SZ"))))
    usb_paths = device_param_paths()
    add(UTweak("usb_pm_reg", CAT_F, f"Gestion d'alimentation USB/HID ({len(usb_paths)} périphériques)",
               "EnhancedPowerManagementEnabled = 0, AllowIdleIrpInD3 = 0, DeviceSelectiveSuspended = 0.", ADV,
               fixed(*[a for p in usb_paths for a in (R("HKLM", p, "EnhancedPowerManagementEnabled", 0, require_key=True),
                                                      R("HKLM", p, "AllowIdleIrpInD3", 0, require_key=True),
                                                      R("HKLM", p, "DeviceSelectiveSuspended", 0, require_key=True))]),
               reboot=True))
    add(UTweak("usb_pm_wmi", CAT_F, "USB/HID : « Autoriser l'ordinateur à éteindre ce périphérique » décoché",
               "Via WMI (MSPower_DeviceEnable).", ADV, fixed(A.WmiUsbPower())))
    add(UTweak("input_queue", CAT_F, "Taille des files d'entrée souris/clavier",
               "mouclass MouseDataQueueSize / kbdclass KeyboardDataQueueSize. Trop bas, des mouvements peuvent être "
               "perdus avec une souris à haute fréquence.", EXPERT,
               lambda opt: [R("HKLM", r"SYSTEM\CurrentControlSet\Services\mouclass\Parameters", "MouseDataQueueSize", int(opt, 16)),
                            R("HKLM", r"SYSTEM\CurrentControlSet\Services\kbdclass\Parameters", "KeyboardDataQueueSize", int(opt, 16))],
               options={"0x20 (32)": "0x20", "0x14 (20)": "0x14", "0x10 (16)": "0x10", "0x64 (100, défaut)": "0x64"},
               default="0x20", reboot=True))
    fx = audio_render_fx_paths()
    add(UTweak("audio_enh", CAT_F, f"Améliorations audio désactivées ({len(fx)} sorties actives)",
               "Coupe les effets audio Windows (« Désactiver toutes les améliorations »). Certains pilotes protègent "
               "cette clé : l'échec est alors signalé.", ADV,
               fixed(*[R("HKLM", p, "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},5", 1) for p in fx]), reboot=True))
    add(UTweak("ifeo_audiodg", CAT_F, "audiodg.exe en priorité haute (IFEO)",
               "Le moteur audio passe en priorité Haute. (Audiosrv tourne dans un svchost partagé : impossible de le "
               "cibler sans toucher d'autres services.)", EXPERT,
               fixed(R("HKLM", rf"{IFEO}\audiodg.exe\PerfOptions", "CpuPriorityClass", 3)), reboot=True))

    # G · Stockage
    add(UTweak("fs_lastaccess", CAT_G, "NTFS : pas de mise à jour de la date de dernier accès",
               "NtfsDisableLastAccessUpdate = 0x80000001 (équivalent fsutil disablelastaccess 1).", SAFE,
               fixed(R("HKLM", FS, "NtfsDisableLastAccessUpdate", 0x80000001)), reboot=True))
    add(UTweak("fs_8dot3", CAT_G, "NTFS : pas de noms courts 8.3", "Très vieux installeurs 16 bits : incompatibles.",
               ADV, fixed(R("HKLM", FS, "NtfsDisable8dot3NameCreation", 1)), reboot=True))
    add(UTweak("fs_mem", CAT_G, "NTFS : cache mémoire augmenté", "NtfsMemoryUsage = 2.", ADV,
               fixed(R("HKLM", FS, "NtfsMemoryUsage", 2)), reboot=True))
    add(UTweak("pwr_hipm", CAT_G, "AHCI/NVMe : HIPM/DIPM désactivé", "Le lien disque ne passe plus en économie d'énergie.",
               ADV, fixed(A.Power(SUB_DISK, "0b2d69d7-a2a1-449c-9680-f91c70521c60", 0, "HIPM/DIPM"))))

    # H · Réseau (jamais dans les profils : réseau déjà sain, les jeux en ligne utilisent l'UDP)
    nic = active_nic()
    if nic:
        name, guid = nic
        iface = rf"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{guid.lower()}"
        add(UTweak("net_nagle", CAT_H, f"Nagle désactivé sur « {name} »",
                   "TcpAckFrequency = 1, TCPNoDelay = 1, TcpDelAckTicks = 0. Ne concerne que le TCP : les jeux en ligne jouent en UDP.",
                   ADV, fixed(R("HKLM", iface, "TcpAckFrequency", 1), R("HKLM", iface, "TCPNoDelay", 1),
                              R("HKLM", iface, "TcpDelAckTicks", 0)), reboot=True, in_profiles=False))
        add(UTweak("net_nic_power", CAT_H, f"Carte « {name} » : économies d'énergie et modération",
                   "EEE, Green Ethernet, Power Saving, Flow Control et Interrupt Moderation désactivés (propriétés "
                   "absentes ignorées). La carte se reconnecte quelques secondes.", EXPERT,
                   fixed(*[A.NicProp(name, k, "0") for k in ("*EEE", "EEE", "EnableGreenEthernet", "GreenEthernet",
                                                               "PowerSavingMode", "*FlowControl", "*InterruptModeration")]),
                   in_profiles=False))
        add(UTweak("net_nic_offload", CAT_H, f"Carte « {name} » : checksum offload désactivé",
                   "Le processeur calcule les sommes de contrôle : plus de charge CPU. À tester.", EXPERT,
                   fixed(*[A.NicProp(name, k, "0") for k in ("*IPChecksumOffloadIPv4", "*TCPChecksumOffloadIPv4",
                                                               "*UDPChecksumOffloadIPv4", "*TCPChecksumOffloadIPv6",
                                                               "*UDPChecksumOffloadIPv6")]), in_profiles=False))
    add(UTweak("net_tcp", CAT_H, "Pile TCP (netsh)", "rss=enabled, rsc=disabled, ecncapability=disabled, "
               "timestamps=disabled, autotuninglevel=normal.", ADV,
               fixed(A.Tcp("rss", "enabled"), A.Tcp("rsc", "disabled"), A.Tcp("ecncapability", "disabled"),
                     A.Tcp("timestamps", "disabled"), A.Tcp("autotuninglevel", "normal")), in_profiles=False))
    afd = r"SYSTEM\CurrentControlSet\Services\AFD\Parameters"
    add(UTweak("net_afd", CAT_H, "AFD : FastSendDatagramThreshold et DoNotHoldNicBuffers", "", ADV,
               lambda opt: [R("HKLM", afd, "FastSendDatagramThreshold", int(opt)), R("HKLM", afd, "DoNotHoldNicBuffers", 1)],
               options={"1500": "1500", "65536": "65536"}, default="1500", reboot=True, in_profiles=False))
    return T


def profile_selection(catalog: list[UTweak], risks: set[str]) -> list[UTweak]:
    return [t for t in catalog if t.in_profiles and not t.irreversible and t.risk in risks and t.category != CAT_H]
