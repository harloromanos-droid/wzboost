"""Optimisations Windows pour le jeu, chacune sauvegardée avant modification
et annulable individuellement ou toutes ensemble.

Seuls des réglages documentés et utiles sont proposés (pas de « tweaks » placebo).
"""
from __future__ import annotations

import ctypes
import re
import subprocess
import winreg
from dataclasses import dataclass, field
from typing import Callable

import psutil

from .store import backup

HKCU, HKLM = winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE
_ROOT_NAMES = {HKCU: "HKCU", HKLM: "HKLM"}
_ROOTS = {v: k for k, v in _ROOT_NAMES.items()}
_NO_WINDOW = 0x08000000


def run(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW,
                       encoding="utf-8", errors="replace")
    return r.stdout + r.stderr


# ---------- Registre ----------

def reg_read(root, path: str, name: str):
    """Retourne (valeur, type) ou None si absente."""
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ) as k:
            return winreg.QueryValueEx(k, name)
    except OSError:
        return None


def reg_write(root, path: str, name: str, value, vtype) -> None:
    with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, vtype, value)


def reg_delete(root, path: str, name: str) -> None:
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


@dataclass
class RegValue:
    root: int
    path: str
    name: str
    value: object
    vtype: int = winreg.REG_DWORD


@dataclass
class Tweak:
    id: str
    label: str
    description: str
    values: list[RegValue] = field(default_factory=list)
    needs_reboot: bool = False
    custom_apply: Callable[[], object] | None = None   # retourne la valeur d'origine à sauvegarder
    custom_revert: Callable[[object], None] | None = None
    custom_check: Callable[[], bool] | None = None

    def is_applied(self) -> bool:
        if self.custom_check:
            return self.custom_check()
        for v in self.values:
            cur = reg_read(v.root, v.path, v.name)
            if cur is None or cur[0] != v.value:
                return False
        return True

    def apply(self) -> None:
        key = f"tweak:{self.id}"
        if self.custom_apply:
            original = self.custom_apply()
            if key not in backup:
                backup.set(key, {"custom": original})
            return
        if key not in backup:  # ne jamais écraser la vraie valeur d'origine
            saved = []
            for v in self.values:
                cur = reg_read(v.root, v.path, v.name)
                saved.append({"root": _ROOT_NAMES[v.root], "path": v.path, "name": v.name,
                              "value": None if cur is None else cur[0],
                              "vtype": None if cur is None else cur[1]})
            backup.set(key, {"reg": saved})
        for v in self.values:
            reg_write(v.root, v.path, v.name, v.value, v.vtype)

    def revert(self) -> bool:
        key = f"tweak:{self.id}"
        saved = backup.get(key)
        if saved is None:
            return False
        if "custom" in saved:
            if self.custom_revert:
                self.custom_revert(saved["custom"])
        else:
            for s in saved["reg"]:
                root = _ROOTS[s["root"]]
                if s["value"] is None:
                    reg_delete(root, s["path"], s["name"])
                else:
                    reg_write(root, s["path"], s["name"], s["value"], s["vtype"])
        backup.delete(key)
        return True


# ---------- Plan d'alimentation ----------

HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
POWER_SAVER = "a1841308-3542-4f0d-a1c6-5a13d9b9f2f3"
_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def active_power_scheme() -> str | None:
    m = _GUID.search(run(["powercfg", "/getactivescheme"]))
    return m.group(0).lower() if m else None


def on_battery() -> bool:
    b = psutil.sensors_battery()
    return b is not None and not b.power_plugged


def _power_apply():
    if on_battery():
        raise RuntimeError("Sur batterie : branche le chargeur avant d'activer le mode performance.")
    original = active_power_scheme()
    out = run(["powercfg", "/setactive", HIGH_PERF])
    if active_power_scheme() != HIGH_PERF:
        # Certains PC (Modern Standby) masquent le plan : on le recrée depuis le modèle Windows.
        dup = _GUID.search(run(["powercfg", "-duplicatescheme", HIGH_PERF]))
        if not dup:
            raise RuntimeError("Plan « Performances élevées » indisponible : " + out.strip())
        run(["powercfg", "/setactive", dup.group(0)])
    return original


def _power_revert(original) -> None:
    if original:
        run(["powercfg", "/setactive", original])


def _power_check() -> bool:
    cur = active_power_scheme()
    saved = backup.get("tweak:power")
    return cur == HIGH_PERF or (saved is not None and cur != saved.get("custom"))


# ---------- Accélération de la souris ----------

_SPI_GETMOUSE, _SPI_SETMOUSE = 0x0003, 0x0004
_SPIF = 0x01 | 0x02  # mise à jour du profil + diffusion du changement
_user32 = ctypes.WinDLL("user32", use_last_error=True)


def _mouse_get() -> list[int]:
    arr = (ctypes.c_int * 3)()
    _user32.SystemParametersInfoW(_SPI_GETMOUSE, 0, arr, 0)
    return list(arr)


def _mouse_set(vals: list[int]) -> None:
    arr = (ctypes.c_int * 3)(*vals)
    _user32.SystemParametersInfoW(_SPI_SETMOUSE, 0, arr, _SPIF)


def _mouse_apply():
    original = _mouse_get()
    _mouse_set([0, 0, 0])
    return original


# ---------- Mise en veille sélective USB ----------

USB_SUB = "2a737441-1930-4402-8d77-b2bebba308a3"
USB_SUSPEND = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"


def _usb_get() -> int | None:
    out = run(["powercfg", "/q", "SCHEME_CURRENT", USB_SUB, USB_SUSPEND])
    vals = re.findall(r":\s*0x([0-9a-f]{8})\s*$", out, re.I | re.M)
    return int(vals[-2], 16) if len(vals) >= 2 else None


def _usb_set(value: int) -> None:
    run(["powercfg", "/setacvalueindex", "SCHEME_CURRENT", USB_SUB, USB_SUSPEND, str(int(value))])
    run(["powercfg", "/setactive", "SCHEME_CURRENT"])


def _usb_apply():
    original = _usb_get()
    _usb_set(0)
    return original


TWEAKS: list[Tweak] = [
    Tweak(
        id="power", label="Plan d'alimentation « Performances élevées »",
        description="Le processeur reste à sa fréquence haute : moins de micro-saccades. Refusé sur batterie.",
        custom_apply=_power_apply, custom_revert=_power_revert, custom_check=_power_check,
    ),
    Tweak(
        id="gamemode", label="Mode Jeu Windows",
        description="Windows donne la priorité au jeu et suspend les mises à jour pendant la partie.",
        values=[RegValue(HKCU, r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1),
                RegValue(HKCU, r"Software\Microsoft\GameBar", "AllowAutoGameMode", 1)],
    ),
    Tweak(
        id="gamedvr", label="Désactiver l'enregistrement en arrière-plan (Xbox Game Bar)",
        description="Évite que Windows enregistre en continu les dernières minutes de jeu (coût GPU et disque).",
        values=[RegValue(HKCU, r"System\GameConfigStore", "GameDVR_Enabled", 0),
                RegValue(HKCU, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0)],
    ),
    Tweak(
        id="hags", label="Planification GPU accélérée par le matériel",
        description="Réduit la latence d'affichage sur les GPU récents (NVIDIA 10xx+, AMD 5000+). Redémarrage requis.",
        values=[RegValue(HKLM, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2)],
        needs_reboot=True,
    ),
    Tweak(
        id="mouseaccel", label="Désactiver l'accélération de la souris",
        description="« Améliorer la précision du pointeur » off : un même geste donne toujours le même déplacement.",
        custom_apply=_mouse_apply, custom_revert=lambda v: _mouse_set(v or [6, 10, 1]),
        custom_check=lambda: _mouse_get() == [0, 0, 0],
    ),
    Tweak(
        id="usbsuspend", label="Désactiver la mise en veille sélective USB",
        description="Empêche Windows de mettre en veille les ports USB (souris, clavier, casque) sur secteur.",
        custom_apply=_usb_apply, custom_revert=lambda v: _usb_set(1 if v is None else v),
        custom_check=lambda: _usb_get() == 0,
    ),
    Tweak(
        id="hvci", label="Désactiver l'intégrité de la mémoire (HVCI)",
        description="Libère du temps processeur (utile quand le CPU limite les FPS). Microsoft le propose pour jouer, "
                    "mais c'est une protection contre les pilotes malveillants en moins. Redémarrage requis. "
                    "Réactive-la si un autre jeu l'exige.",
        values=[RegValue(HKLM, r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity",
                         "Enabled", 0)],
        needs_reboot=True,
    ),
    Tweak(
        id="mpo", label="Désactiver les Multiplane Overlays (MPO)",
        description="À n'activer que si tu as des écrans noirs ou du scintillement en jeu. Redémarrage requis.",
        values=[RegValue(HKLM, r"SOFTWARE\Microsoft\Windows\Dwm", "OverlayTestMode", 5)],
        needs_reboot=True,
    ),
]


def revert_all() -> list[str]:
    reverted = []
    for t in TWEAKS:
        try:
            if t.revert():
                reverted.append(t.label)
        except OSError:
            pass
    return reverted
