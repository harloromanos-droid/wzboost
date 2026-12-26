"""Analyse de l'input lag : réglages du PC, réglages du jeu (lecture seule),
fréquence d'interrogation de la souris et mesure réelle en jeu via PresentMon (Intel).

Rien ici ne modifie le jeu. Les fichiers de réglages des jeux sont seulement LUS.
PresentMon lit les événements système de Windows (ETW) : il n'injecte rien dans le jeu.
"""
from __future__ import annotations

import csv
import ctypes
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
from collections import Counter
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from . import diagnostics, lock, winopt
from .games import LMB, NAMES_OR, VODKA, WARZONE, Game, by_process
from .store import APP_DIR, settings

OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"


@dataclass
class Check:
    title: str
    status: str
    detail: str
    fix: str = ""


# ---------- Fréquence de l'écran ----------

class _DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD), ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD),
    ]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DEVMODEW)]
_user32.EnumDisplaySettingsW.restype = wintypes.BOOL
_ENUM_CURRENT = 0xFFFFFFFF


def display_modes() -> list[tuple[str, int, int, int, int]]:
    """[(écran, largeur, hauteur, Hz actuel, Hz max à cette résolution)]."""
    from .display import list_displays
    out = []
    for dev in list_displays():
        cur = _DEVMODEW()
        cur.dmSize = ctypes.sizeof(_DEVMODEW)
        if not _user32.EnumDisplaySettingsW(dev, _ENUM_CURRENT, ctypes.byref(cur)):
            continue
        best, i = cur.dmDisplayFrequency, 0
        while True:
            m = _DEVMODEW()
            m.dmSize = ctypes.sizeof(_DEVMODEW)
            if not _user32.EnumDisplaySettingsW(dev, i, ctypes.byref(m)):
                break
            if (m.dmPelsWidth, m.dmPelsHeight) == (cur.dmPelsWidth, cur.dmPelsHeight):
                best = max(best, m.dmDisplayFrequency)
            i += 1
        out.append((dev, cur.dmPelsWidth, cur.dmPelsHeight, cur.dmDisplayFrequency, best))
    return out


# ---------- Réglages de Warzone (lecture seule) ----------

_LINE = re.compile(r"^(\w+)@(\d+);[^=]*=\s*(.*?)\s*(?://.*)?$")


def warzone_settings_file() -> Path | None:
    roots = [Path(os.environ.get("LOCALAPPDATA", "")) / "Activision" / "Call of Duty" / "players",
             Path.home() / "Documents" / "Call of Duty" / "players"]
    files = [p for r in roots if r.is_dir() for p in r.glob("s.1.0.cod*.txt0")]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def read_warzone_settings(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    with path.open("r", encoding="utf-8", errors="replace") as f:  # lecture seule
        for line in f:
            m = _LINE.match(line.strip())
            if m and m.group(1) not in values:
                values[m.group(1)] = m.group(3)
    return values


def _is_true(v: str | None) -> bool:
    return (v or "").strip().lower() in ("true", "1", "enabled", "enabled + boost")


def warzone_checks(vendor: str, refresh: int) -> list[Check]:
    path = warzone_settings_file()
    if not path:
        return [Check("Réglages de Warzone", INFO, "Fichier de réglages introuvable (lance le jeu une fois).")]
    s = read_warzone_settings(path)
    checks: list[Check] = []
    vs = s.get("VSync", "")
    checks.append(Check("V-Sync en jeu", OK if vs.lower() == "disabled" else BAD,
                        f"V-Sync : {vs or 'inconnu'}",
                        "" if vs.lower() == "disabled" else "Désactive la V-Sync : elle ajoute au moins une image de latence."))
    if vendor == "amd":
        on = _is_true(s.get("AmdAntilag2"))
        checks.append(Check("AMD Anti-Lag 2 (en jeu)", OK if on else BAD,
                            "Activé" if on else "Désactivé",
                            "" if on else "Active « AMD Anti-Lag 2 » dans Graphismes : c'est le réglage qui réduit le plus "
                                          "la latence quand la carte graphique est à 100 %."))
    elif vendor == "nvidia":
        v = s.get("NvidiaReflex", "")
        on = _is_true(v)
        checks.append(Check("NVIDIA Reflex (en jeu)", OK if on else BAD, f"Reflex : {v or 'inconnu'}",
                            "" if on else "Active NVIDIA Reflex (Activé + Boost) dans Graphismes."))
    fg = [k for k in ("FSRFrameInterpolation", "DLSSFrameGeneration") if _is_true(s.get(k))]
    checks.append(Check("Génération d'images", BAD if fg else OK,
                        "Activée (" + ", ".join(fg) + ")" if fg else "Désactivée",
                        "Désactive la génération d'images : elle ajoute de la latence." if fg else ""))
    mode = s.get("DisplayMode", "")
    checks.append(Check("Mode d'affichage", INFO, mode or "inconnu",
                        "En plein écran fenêtré, la latence est identique au plein écran SI Windows affiche "
                        "l'image en « Independent Flip ». Vérifie-le avec la mesure en jeu ci-dessous."))
    cap = _is_true(s.get("CapFps"))
    maxfps = s.get("MaxFpsInGame", "?")
    checks.append(Check("Limite de FPS", INFO, f"{'Activée à ' + maxfps if cap else 'Désactivée'} (écran {refresh} Hz)",
                        "Avec Anti-Lag 2/Reflex actif, sans limite c'est le plus réactif. Sans eux, et si la carte "
                        "graphique est à 99 %, une limite légèrement sous tes FPS moyens réduit la latence."))
    if _is_true(s.get("DynamicSceneResolution")):
        checks.append(Check("Résolution dynamique", INFO, "Activée",
                            "Le jeu baisse la résolution pour tenir les FPS : bon pour la latence, l'image peut être moins nette."))
    checks.append(Check("Fichier lu", INFO, str(path), "Lecture seule : l'application ne modifie jamais ce fichier."))
    return checks


# ---------- Réglages de Vodka RDNA (lecture seule) ----------

VODKA_DIR = Path(os.environ.get("APPDATA", "")) / "app.vglalala.vodka-rdna"
_INI_LINE = re.compile(r"^\s*(\w+)\s*=\s*(.*?)\s*$")


def vodka_launcher_config() -> dict:
    """Réglages du lanceur ({} si absents ou illisibles)."""
    try:
        cfg = json.loads((VODKA_DIR / "launcher-config.json").read_text(encoding="utf-8-sig"))
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def vodka_settings_file(config: dict) -> Path | None:
    """settings.ini du menu F10 : <dossier data>/<identifiant du jeu>/settings.ini."""
    data = Path((config.get("paths") or {}).get("dataDir") or VODKA_DIR / "data")
    files = list(data.glob("*/settings.ini")) if data.is_dir() else []
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def read_vodka_settings(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():  # lecture seule
        m = _INI_LINE.match(line)  # les commentaires commencent par « ; »
        if m:
            values[m.group(1).lower()] = m.group(2).lower()
    return values


def vodka_checks(vendor: str, refresh: int) -> list[Check]:
    config = vodka_launcher_config()
    path = vodka_settings_file(config)
    if not path:
        return [Check("Réglages de Vodka RDNA", INFO, "Fichier settings.ini introuvable (lance le jeu une fois).")]
    s = read_vodka_settings(path)
    launch = config.get("launch") or {}
    checks: list[Check] = []

    def shown(key: str) -> str:
        return s.get(key) or "par défaut"

    # Génération d'images et Anti-Lag 2 vont ensemble : Vodka coupe Anti-Lag pendant qu'il génère des images
    # (sa doc : les deux à la fois bloquaient chaque image ~200 ms sur certaines cartes).
    fg = s.get("frame_generation", "default") in ("2x", "3x", "4x")
    anti_lag = s.get("anti_lag") == "on"
    checks.append(Check("Génération d'images", WARN if fg else OK, f"Activée ({shown('frame_generation')})" if fg else "Désactivée",
                        "Image plus fluide, mais plus de latence. Si la réactivité compte plus, mets-la sur « off » "
                        "(menu F10)." if fg else ""))
    if vendor == "amd":
        if fg:
            checks.append(Check("AMD Anti-Lag 2", INFO, "Activé" if anti_lag else "Désactivé",
                                "Vodka ne l'utilise pas pendant la génération d'images : rien à changer tant qu'elle est active."))
        else:
            checks.append(Check("AMD Anti-Lag 2", OK if anti_lag else BAD, "Activé" if anti_lag else "Désactivé",
                                "" if anti_lag else "Active « AMD Anti-Lag 2 » dans le menu F10 : il réduit la latence quand "
                                                    "la carte graphique est à fond."))
    up = s.get("upscaler", "default")
    wrong = vendor == "amd" and up == "dlss"
    checks.append(Check("Upscaler", WARN if wrong else OK if up in ("fsr", "xess", "dlss") else INFO,
                        f"{shown('upscaler')} · {shown('upscaler_mode')}",
                        "DLSS ne marche que sur NVIDIA : choisis FSR (menu F10)." if wrong else
                        "Pour gagner des FPS : mode « balanced » ou « performance »."))
    if s.get("neural_rendering") == "on":
        checks.append(Check("Neural Rendering", WARN, "Activé", "Coûte plusieurs millisecondes de carte graphique par "
                                                                "image : coupe-le pour gagner des FPS."))
    checks.append(Check("Limite de FPS", INFO, f"{shown('frame_rate')} (écran {refresh} Hz)",
                        "Le menu F10 va jusqu'à 60, hors images générées."))
    if launch:
        vsync = bool(launch.get("vsync"))
        checks.append(Check("V-Sync (lanceur)", BAD if vsync else OK, "Activée" if vsync else "Désactivée",
                            "Désactive-la dans le lanceur : elle ajoute de la latence." if vsync else ""))
        if launch.get("allowTearing") is False:
            checks.append(Check("Tearing autorisé (lanceur)", WARN, "Non", "Autorise-le pour réduire la latence."))
        checks.append(Check("Profil du lanceur", INFO, f"{launch.get('console', '?')} · graphismes "
                            f"{launch.get('graphicsPreset', '?')}",
                            "Le profil Series S et un préréglage plus bas demandent moins à la carte graphique."))
    checks.append(Check("Fichier lu", INFO, str(path), "Lecture seule : l'application ne modifie jamais ce fichier."))
    return checks


# ---------- Réglages de LARP More Better (lecture seule) ----------

# Valeurs par défaut de la 0.9.1 : lmb.toml ne contient que les réglages changés.
LMB_DEFAULTS = {"upscaler": "dlss", "upscaler_mode": "quality", "fg_backend": "auto", "fg_multiplier": "off",
                "latency_mode": "reflex", "frame_rate": 0, "vsync": False, "no_tearing": False}


def lmb_dir() -> Path | None:
    """Dossier du jeu, trouvé grâce au lanceur ouvert puis retenu pour les fois suivantes.
    Seul le lanceur est interrogé : le processus du jeu n'est jamais ouvert."""
    for pid, name in lock.process_table().items():
        if name == "larp-launcher.exe":
            try:
                folder = Path(psutil.Process(pid).exe()).parent
            except (psutil.Error, OSError):
                continue
            if (folder / "lmb.toml").is_file():
                if settings.get("lmb_dir") != str(folder):
                    settings.set("lmb_dir", str(folder))
                return folder
    saved = settings.get("lmb_dir")
    return Path(saved) if saved and (Path(saved) / "lmb.toml").is_file() else None


def read_lmb_settings(path: Path) -> dict:
    """Réglages à plat, complétés par les valeurs par défaut."""
    values = dict(LMB_DEFAULTS)
    with path.open("rb") as f:  # lecture seule
        doc = tomllib.load(f)
    for section in ("meta", "graphics", "display"):
        values.update(doc.get(section) or {})
    return values


def lmb_checks(vendor: str, refresh: int) -> list[Check]:
    folder = lmb_dir()
    if folder is None:
        return [Check("Réglages de LARP More Better", INFO, "Fichier lmb.toml introuvable.",
                      "Ouvre le lanceur de LARP More Better, puis relance l'analyse.")]
    path = folder / "lmb.toml"
    try:
        s = read_lmb_settings(path)
    except (OSError, ValueError) as e:
        return [Check("Réglages de LARP More Better", WARN, f"lmb.toml illisible : {e}")]
    checks: list[Check] = []

    fg = s["fg_multiplier"] != "off" and s["fg_backend"] != "off"
    checks.append(Check("Génération d'images", WARN if fg else OK,
                        f"Activée ({s['fg_multiplier']})" if fg else "Désactivée",
                        "Image plus fluide, mais plus de latence. Si la réactivité compte plus, mets « Frame generation "
                        "multiplier » sur « off » (menu F10)." if fg else ""))
    mode = s["latency_mode"]
    if vendor == "nvidia":
        checks.append(Check("Mode de latence", BAD if mode == "off" else OK, mode,
                            "Active Reflex dans le menu F10." if mode == "off" else ""))
    elif mode != "off":
        checks.append(Check("Mode de latence", INFO, f"{mode} (sans effet sur cette carte)",
                            "Reflex demande une carte NVIDIA et le jeu ne propose pas d'Anti-Lag 2. Mettre « off » ne "
                            "change rien à la latence, mais retire l'avertissement du lanceur."))
    up = s["upscaler"]
    wrong = vendor != "nvidia" and up == "dlss"
    checks.append(Check("Upscaler", WARN if wrong else OK if up != "off" else INFO, f"{up} · {s['upscaler_mode']}",
                        "DLSS ne marche que sur NVIDIA : choisis FSR ou XeSS." if wrong else
                        "" if s["upscaler_mode"] in ("perf", "ultra-perf") else "Pour gagner des FPS : mode « perf »."))
    cap = s["frame_rate"]
    checks.append(Check("Limite de FPS", INFO, f"{cap or 'Illimitée'} (écran {refresh} Hz)",
                        "Fenêtre en arrière-plan, le jeu descend à 30 FPS par défaut : c'est normal."))
    checks.append(Check("V-Sync", BAD if s["vsync"] else OK, "Activée" if s["vsync"] else "Désactivée",
                        "Désactive-la : elle ajoute de la latence." if s["vsync"] else ""))
    if s["no_tearing"]:
        checks.append(Check("Tearing", WARN, "Interdit", "Désactive « Disable tearing » pour réduire la latence."))
    checks.append(Check("Préréglage", INFO, str(s.get("launcher_preset") or s.get("profile") or "?"),
                        "Series S demande moins à la carte graphique que Series X."))
    version = f" (version {s['last_version']})" if s.get("last_version") else ""
    checks.append(Check("Fichier lu", INFO, f"{path}{version}", "Lecture seule : l'application ne modifie jamais ce fichier."))
    return checks


_GAME_CHECKS = {VODKA: vodka_checks, LMB: lmb_checks, WARZONE: warzone_checks}


def game_checks(vendor: str, refresh: int) -> list[Check]:
    """Réglages du jeu lancé ; sans jeu lancé, ceux du premier jeu installé trouvé."""
    game = lock.game_state().game
    if game is None:
        game = LMB if lmb_dir() else VODKA if VODKA_DIR.is_dir() else WARZONE
        note = "Aucun jeu lancé. Pour analyser un autre jeu, lance-le puis recommence."
    else:
        note = ""
    return [Check("Jeu analysé", INFO, game.label, note)] + _GAME_CHECKS[game](vendor, refresh)


# ---------- Système ----------

OVERLAYS = {
    "xboxgamebarwidgets.exe": "Widgets Xbox Game Bar",
    "msiafterburner.exe": "MSI Afterburner (sondes capteurs)",
    "rtss.exe": "RivaTuner (surcouche + limiteur externe)",
    "lively.exe": "Lively Wallpaper (fond d'écran animé)",
    "livelywpf.exe": "Lively Wallpaper (fond d'écran animé)",
    "wallpaper32.exe": "Wallpaper Engine",
    "wallpaper64.exe": "Wallpaper Engine",
    "overwolf.exe": "Overwolf (surcouche)",
    "medal.exe": "Medal (capture)",
    "outplayed.exe": "Outplayed (capture)",
    "obs64.exe": "OBS (capture)",
    "sunshine.exe": "Sunshine (serveur de streaming)",
    "amdow.exe": "Surcouche AMD",
    "ssoverlay.exe": "Surcouche SteelSeries GG (clips Moments : gardée par l'application)",
    "nvidia share.exe": "NVIDIA ShadowPlay (enregistrement)",
    "nvidia overlay.exe": "Surcouche NVIDIA",
    "discord.exe": "Discord (surcouche en jeu si activée)",
}


def vbs_status() -> tuple[bool, bool]:
    out = winopt.run(["powershell", "-NoProfile", "-Command",
                      "$d = Get-CimInstance -Namespace root\\Microsoft\\Windows\\DeviceGuard Win32_DeviceGuard; "
                      "\"$($d.VirtualizationBasedSecurityStatus)|$($d.SecurityServicesRunning -join ',')\""])
    try:
        vbs, services = out.strip().splitlines()[-1].split("|")
        return vbs.strip() == "2", "2" in services.split(",")
    except (ValueError, IndexError):
        return False, False


def usb_suspend_ac() -> int | None:
    return winopt._usb_get()


def system_checks() -> tuple[list[Check], str, int]:
    checks: list[Check] = []
    gpus = [g for g, _, _ in diagnostics.gpu_info() if "virtual" not in g.lower()]
    gpu = " / ".join(gpus) or "inconnue"
    vendor = "amd" if any("amd" in g.lower() or "radeon" in g.lower() for g in gpus) else \
        "nvidia" if any("nvidia" in g.lower() for g in gpus) else "autre"
    checks.append(Check("Carte graphique", INFO, gpu))

    refresh = 0
    modes = display_modes()
    for dev, w, h, hz, best in modes:
        refresh = max(refresh, hz)
        ok = hz >= best
        checks.append(Check(f"Fréquence écran {dev}", OK if ok else BAD, f"{w}×{h} à {hz} Hz (max {best} Hz)",
                            "" if ok else f"Passe l'écran à {best} Hz (Paramètres > Affichage > Affichage avancé)."))
    if len(modes) > 1:
        checks.append(Check("Plusieurs écrans actifs", WARN, f"{len(modes)} écrans",
                            "Des écrans à des fréquences différentes peuvent forcer Windows à recomposer l'image. "
                            "Si la mesure en jeu montre « Composed », désactive les écrans secondaires (ou virtuels)."))

    vbs, hvci = vbs_status()
    if hvci:
        checks.append(Check("Intégrité de la mémoire (HVCI)", WARN, "Activée",
                            "Coûte du temps processeur, surtout quand le CPU limite les FPS. Microsoft indique qu'on peut "
                            "la couper pour jouer, au prix d'une protection en moins (onglet Input lag > réglages)."))
    else:
        checks.append(Check("Intégrité de la mémoire (HVCI)", OK, "Désactivée" + (" (VBS actif)" if vbs else "")))

    tw = {t.id: t for t in winopt.TWEAKS}
    for tid, title, fix in (("power", "Plan d'alimentation", "Active « Performances élevées »."),
                            ("hags", "Planification GPU matérielle", "Active-la (redémarrage)."),
                            ("gamemode", "Mode Jeu Windows", "Active-le."),
                            ("gamedvr", "Enregistrement en arrière-plan", "Désactive-le.")):
        on = tw[tid].is_applied()
        checks.append(Check(title, OK if on else WARN, "OK" if on else "Non optimisé", "" if on else fix))
    usb = usb_suspend_ac()
    if usb is not None:
        checks.append(Check("Mise en veille sélective USB", OK if usb == 0 else WARN,
                            "Désactivée" if usb == 0 else "Activée",
                            "" if usb == 0 else "Désactive-la pour éviter qu'un port USB (souris, clavier) se mette en veille."))
    mouse_acc = tw["mouseaccel"].is_applied()
    checks.append(Check("Accélération de la souris", OK if mouse_acc else WARN,
                        "Désactivée" if mouse_acc else "Activée", "" if mouse_acc else "Désactive-la (onglet PC)."))

    table = lock.process_table()
    running = sorted({OVERLAYS[n] for n in table.values() if n in OVERLAYS})
    if running:
        checks.append(Check("Surcouches et captures actives", WARN, ", ".join(running),
                            "Une surcouche par-dessus le jeu peut empêcher l'« Independent Flip » (+1 image de latence). "
                            "Ferme ce qui ne sert pas, puis vérifie avec la mesure en jeu."))
    else:
        checks.append(Check("Surcouches et captures actives", OK, "Aucune détectée"))
    return checks, vendor, refresh


def full_analysis() -> list[Check]:
    checks, vendor, refresh = system_checks()
    return checks + game_checks(vendor, refresh)


# ---------- Fréquence d'interrogation de la souris (Raw Input) ----------

_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", _WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class _RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]


_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = _LRESULT
_user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
_user32.RegisterClassW.restype = wintypes.ATOM
_user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                    wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
_user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
_user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.DispatchMessageW.restype = _LRESULT


def measure_mouse_polling(seconds: float = 4.0) -> tuple[int, int]:
    """Bouge la souris en cercles pendant la mesure. Retourne (Hz estimés, nombre d'événements)."""
    stamps: list[float] = []

    @_WNDPROC
    def proc(hwnd, msg, wparam, lparam):
        if msg == 0x00FF:  # WM_INPUT
            stamps.append(time.perf_counter())
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    cls_name = f"WZBoostRawInput{os.getpid()}{int(time.time() * 1000) % 100000}"
    wc = _WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.lpszClassName = cls_name
    if not _user32.RegisterClassW(ctypes.byref(wc)):
        raise RuntimeError("Impossible de créer la fenêtre de mesure.")
    hwnd = _user32.CreateWindowExW(0, cls_name, None, 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)
    rid = _RAWINPUTDEVICE(0x01, 0x02, 0x00000100, hwnd)  # souris, RIDEV_INPUTSINK
    if not _user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(_RAWINPUTDEVICE)):
        _user32.DestroyWindow(hwnd)
        raise RuntimeError("Impossible d'écouter la souris.")
    msg = wintypes.MSG()
    end = time.perf_counter() + seconds
    try:
        while time.perf_counter() < end:
            if _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
            else:
                time.sleep(0.0002)
    finally:
        rid.dwFlags, rid.hwndTarget = 0x00000001, None  # RIDEV_REMOVE
        _user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(_RAWINPUTDEVICE))
        _user32.DestroyWindow(hwnd)
    if len(stamps) < 50:
        return 0, len(stamps)
    # Taux par tranches de 100 ms en mouvement continu ; on garde le haut de la distribution.
    rates, start, n = [], stamps[0], 0
    for t in stamps:
        if t - start >= 0.1:
            rates.append(n / (t - start))
            start, n = t, 0
        n += 1
    rates.sort()
    hz = rates[int(len(rates) * 0.9)] if rates else 0
    return int(round(hz)), len(stamps)


def polling_verdict(hz: int) -> Check:
    if hz == 0:
        return Check("Souris", INFO, "Pas assez de mouvements", "Relance la mesure en bougeant la souris en cercles rapides.")
    if hz >= 900:
        return Check("Souris", OK, f"≈ {hz} Hz", "")
    if hz >= 450:
        return Check("Souris", WARN, f"≈ {hz} Hz", "Mets la souris à 1000 Hz (ou plus) dans son logiciel (G HUB, etc.).")
    return Check("Souris", BAD, f"≈ {hz} Hz", "Mets la souris à 1000 Hz dans son logiciel : à 125 Hz, chaque mouvement "
                                              "peut arriver jusqu'à 8 ms en retard.")


# ---------- Mesure en jeu avec PresentMon ----------

PRESENTMON_VERSION = "2.6.0"
PRESENTMON_URL = (f"https://github.com/GameTechDev/PresentMon/releases/download/v{PRESENTMON_VERSION}/"
                  f"PresentMon-{PRESENTMON_VERSION}-x64.exe")
TOOLS_DIR = APP_DIR / "tools"


def find_presentmon() -> Path | None:
    dirs = [TOOLS_DIR, Path(sys.executable).parent]
    for d in dirs:
        hits = sorted(d.glob("PresentMon*.exe")) if d.is_dir() else []
        if hits:
            return hits[-1]
    return None


def download_presentmon() -> Path:
    """Téléchargé seulement quand l'utilisateur clique : PresentMon officiel d'Intel sur GitHub."""
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    dest = TOOLS_DIR / f"PresentMon-{PRESENTMON_VERSION}-x64.exe"
    tmp = dest.with_suffix(".part")
    req = urllib.request.Request(PRESENTMON_URL, headers={"User-Agent": "LMBBoost"})
    with urllib.request.urlopen(req, timeout=60) as r, tmp.open("wb") as f:
        f.write(r.read())
    os.replace(tmp, dest)
    return dest


@dataclass
class FrameStats:
    frames: int
    fps_avg: float
    fps_1low: float
    frametime_avg: float
    gpu_busy_ratio: float | None
    present_mode: str
    latency_ms: float | None
    latency_kind: str
    display_latency_ms: float | None
    gpu_latency_ms: float | None = None   # début de l'image (CPU) → début du travail GPU (file d'attente)
    gpu_time_ms: float | None = None      # durée du rendu sur la carte graphique
    gpu_wait_ms: float | None = None      # temps où le GPU attend pendant l'image
    verdict: list[Check] = field(default_factory=list)


def _norm(name: str) -> str:
    n = name.strip().lower()
    return n[2:] if n.startswith("ms") else n


def _col(row_keys: dict[str, str], *candidates: str) -> str | None:
    for c in candidates:
        if c in row_keys:
            return row_keys[c]
    return None


def _floats(rows, key) -> list[float]:
    vals = []
    if key is None:
        return vals
    for r in rows:
        try:
            v = float(r[key])
            if v > 0:
                vals.append(v)
        except (TypeError, ValueError):
            pass
    return vals


def parse_presentmon_csv(path: Path, game: Game = VODKA) -> FrameStats:
    with path.open(newline="", encoding="utf-8", errors="replace") as f:
        rows = list(csv.DictReader(f))
    if rows and "Application" in rows[0]:
        rows = [r for r in rows if (r.get("Application") or "").lower() in game.processes] or rows
    if len(rows) < 30:
        raise RuntimeError("Pas assez d'images capturées : le jeu doit être en partie (pas dans un menu) pendant la mesure.")
    keys = {_norm(k): k for k in rows[0].keys()}
    ft = _floats(rows, _col(keys, "frametime", "betweenpresents", "betweendisplaychange"))
    gpu = _floats(rows, _col(keys, "gpubusy", "gpuactive"))
    lat_key, lat_kind = None, ""
    for cand, kind in (("allinputtophotonlatency", "entrée → affichage"), ("clicktophotonlatency", "clic → affichage"),
                       ("pclatency", "latence PC")):
        k = _col(keys, cand)
        if k and _floats(rows, k):
            lat_key, lat_kind = k, kind
            break
    lat = _floats(rows, lat_key)
    disp = _floats(rows, _col(keys, "displaylatency", "untildisplayed"))
    pm_key = _col(keys, "presentmode")
    modes = Counter((r.get(pm_key) or "?") for r in rows) if pm_key else Counter()
    mode = modes.most_common(1)[0][0] if modes else "inconnu"

    ft_sorted = sorted(ft)
    avg_ft = statistics.fmean(ft)
    p99 = ft_sorted[min(len(ft_sorted) - 1, int(len(ft_sorted) * 0.99))]
    stats = FrameStats(
        frames=len(ft), fps_avg=1000 / avg_ft, fps_1low=1000 / p99, frametime_avg=avg_ft,
        gpu_busy_ratio=(statistics.fmean(gpu) / avg_ft) if gpu else None, present_mode=mode,
        latency_ms=statistics.fmean(lat) if lat else None, latency_kind=lat_kind,
        display_latency_ms=statistics.fmean(disp) if disp else None,
    )
    for attr, cands in (("gpu_latency_ms", ("gpulatency", "untilrenderstart")),
                        ("gpu_time_ms", ("gputime",)), ("gpu_wait_ms", ("gpuwait",))):
        vals = _floats(rows, _col(keys, *cands))
        if vals:
            setattr(stats, attr, statistics.fmean(vals))
    stats.verdict = frame_verdict(stats, game)
    return stats


def frame_verdict(s: FrameStats, game: Game) -> list[Check]:
    v: list[Check] = [Check("Jeu mesuré", INFO, game.label)]
    fps_ok = s.fps_avg >= game.fps_goal and s.fps_1low >= game.fps_low_goal
    v.append(Check("FPS", OK if fps_ok else BAD,
                   f"{s.fps_avg:.0f} FPS en moyenne, 1 % bas à {s.fps_1low:.0f} FPS ({s.frametime_avg:.1f} ms par image)",
                   "" if fps_ok else f"Sous l'objectif ({game.fps_goal} FPS, 1 % bas {game.fps_low_goal}). "
                                     + (game.goal_note + " " if game.goal_note else "") +
                                     "Regarde ci-dessous ce qui limite (processeur ou carte graphique)."))
    low = s.present_mode.lower()
    if "independent flip" in low:
        v.append(Check("Mode de présentation", OK, s.present_mode,
                       "Windows envoie l'image directement à l'écran : pas de latence ajoutée par le bureau."))
    elif "composed" in low or "copy" in low:
        v.append(Check("Mode de présentation", BAD, s.present_mode,
                       "Windows recompose l'image avant de l'afficher (≈ +1 image de latence). Ferme les surcouches "
                       "(Game Bar, AMD, Afterburner, Discord), désactive les écrans secondaires, ou passe le jeu en « Plein écran »."))
    else:
        v.append(Check("Mode de présentation", INFO, s.present_mode))
    if s.gpu_busy_ratio is not None:
        r = s.gpu_busy_ratio
        if r >= 0.95:
            v.append(Check("Ce qui limite", WARN, f"Carte graphique (occupée {r * 100:.0f} % du temps)",
                           "Quand le GPU est à fond, des images s'accumulent en file d'attente. " + game.gpu_tip))
        elif r <= 0.8:
            v.append(Check("Ce qui limite", INFO, f"Processeur (GPU occupé {r * 100:.0f} % du temps)",
                           "Pas de file d'attente GPU : bon pour la latence. " + game.cpu_tip))
        else:
            v.append(Check("Ce qui limite", OK, f"Équilibré (GPU occupé {r * 100:.0f} % du temps)"))
    if s.gpu_latency_ms is not None:
        q = s.gpu_latency_ms
        frames_q = q / s.frametime_avg if s.frametime_avg else 0
        status = OK if frames_q < 0.5 else WARN if frames_q < 1.0 else BAD
        v.append(Check("Latence carte graphique (file d'attente)", status,
                       f"{q:.1f} ms avant que le GPU commence l'image (≈ {frames_q:.1f} image)",
                       "" if status == OK else "Des images attendent avant d'être rendues. " + game.gpu_tip))
    if s.gpu_time_ms is not None:
        v.append(Check("Temps de rendu carte graphique", INFO, f"{s.gpu_time_ms:.1f} ms par image"
                       + (f" (dont {s.gpu_wait_ms:.1f} ms d'attente)" if s.gpu_wait_ms else "")))
    if s.display_latency_ms is not None:
        v.append(Check("Latence d'affichage (envoi → écran)", INFO, f"{s.display_latency_ms:.1f} ms en moyenne"))
    if s.latency_ms is not None:
        v.append(Check(f"Input lag total mesuré ({s.latency_kind})", INFO, f"{s.latency_ms:.1f} ms en moyenne",
                       "Hors souris et temps de réponse de l'écran, qui s'ajoutent (≈ 1 ms + 1 à 5 ms)."))
    else:
        v.append(Check("Input lag total", INFO, "Non mesuré",
                       "Bouge la souris pendant toute la mesure pour obtenir la latence entrée → affichage."))
    return v


def capture_in_game(seconds: int = 20) -> FrameStats:
    exe = find_presentmon()
    if exe is None:
        raise RuntimeError("PresentMon n'est pas installé.")
    state = lock.game_state()
    if state.game is None:
        raise RuntimeError(f"Aucun jeu lancé ({NAMES_OR}).")
    # Le nom exact du processus en cours (vodka.exe ou vodka-znver5.exe, par exemple).
    table = lock.process_table()
    names = sorted({table[p] for p in state.pids if by_process(table.get(p, "")) is state.game})
    if not names:
        raise RuntimeError("Le jeu vient de se fermer.")
    out = Path(tempfile.gettempdir()) / f"wzboost_pm_{int(time.time())}.csv"
    cmd = [str(exe), "--process_name", names[0], "--output_file", str(out),
           "--timed", str(seconds), "--terminate_after_timed", "--stop_existing_session",
           "--session_name", "WZBoostCapture"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=seconds + 30,
                       creationflags=0x08000000, encoding="utf-8", errors="replace")
    csvs = sorted(out.parent.glob(out.stem + "*.csv"), key=lambda p: p.stat().st_size, reverse=True)
    if not csvs:
        raise RuntimeError("PresentMon n'a rien enregistré : " + (r.stderr or r.stdout).strip()[-300:])
    try:
        return parse_presentmon_csv(csvs[0], state.game)
    finally:
        for p in csvs:
            try:
                p.unlink()
            except OSError:
                pass
