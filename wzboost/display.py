"""Filtre couleur statique de l'écran, via la rampe gamma de Windows (GDI).

C'est le même mécanisme que les réglages « Black eQualizer » des écrans gaming ou
les outils de calibration : une table de correspondance fixe appliquée par la carte
graphique à TOUT l'affichage. Rien n'est lu ni modifié dans le jeu, et le filtre ne
s'adapte pas à l'image (il est statique).

Limites connues :
- sans effet quand le HDR Windows est activé ;
- Windows refuse les courbes trop éloignées de la normale tant que la clé
  GdiIcmGammaRange n'est pas réglée à 256 (fait par ensure_full_gamma_range,
  un redémarrage peut être nécessaire la première fois).
"""
from __future__ import annotations

import ctypes
import winreg
from ctypes import wintypes
from dataclasses import asdict, dataclass

from .store import backup

_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

_Ramp = (wintypes.WORD * 256) * 3
_DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x1


class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


_user32.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DISPLAY_DEVICEW), wintypes.DWORD]
_user32.EnumDisplayDevicesW.restype = wintypes.BOOL
_gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
_gdi32.CreateDCW.restype = wintypes.HDC
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.DeleteDC.restype = wintypes.BOOL
_gdi32.GetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
_gdi32.GetDeviceGammaRamp.restype = wintypes.BOOL
_gdi32.SetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
_gdi32.SetDeviceGammaRamp.restype = wintypes.BOOL

RampList = list[list[int]]  # 3 canaux (R, V, B) x 256 valeurs 0..65535


@dataclass
class FilterSettings:
    gamma: float = 1.0       # > 1 éclaircit les tons moyens
    shadows: float = 0.0     # 0..1 : relève les zones sombres sans brûler les blancs
    brightness: float = 0.0  # -0.2..0.2
    contrast: float = 1.0    # 0.7..1.5
    red: float = 1.0         # gain par canal 0.8..1.2
    green: float = 1.0
    blue: float = 1.0
    saturation: float = 100.0  # vibrance via le pilote AMD (100 = neutre, 200 = max)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "FilterSettings":
        base = cls()
        for k, v in (d or {}).items():
            if hasattr(base, k):
                setattr(base, k, float(v))
        return base


# Saturation : les guides Warzone conseillent une Digital Vibrance NVIDIA de ~52 à 80 % (50 % = neutre).
# Équivalent AMD (100 = neutre, 200 = max) : environ 125 à 175.
PRESETS: dict[str, FilterSettings] = {
    "Neutre": FilterSettings(),
    "Vibrant (couleurs vives)": FilterSettings(gamma=1.05, shadows=0.2, contrast=1.05, saturation=140),
    "Vibrant + lumineux": FilterSettings(gamma=1.15, shadows=0.4, contrast=1.05, brightness=0.02, saturation=150),
    "Ultra vibrant": FilterSettings(gamma=1.1, shadows=0.3, contrast=1.1, brightness=0.01, saturation=175),
    "Ombres + (zones sombres)": FilterSettings(gamma=1.15, shadows=0.55, contrast=1.05, saturation=115),
    "Clarté (contraste)": FilterSettings(gamma=1.05, shadows=0.25, contrast=1.15, brightness=0.01, saturation=120),
    "Nuit (cartes sombres)": FilterSettings(gamma=1.3, shadows=0.8, brightness=0.03, contrast=1.0, saturation=115),
    "Tons froids": FilterSettings(gamma=1.1, shadows=0.35, contrast=1.08, red=0.95, blue=1.05, saturation=120),
}


def tone_curve(x: float, s: FilterSettings) -> float:
    """Courbe de base (avant gains par canal). x et le résultat sont dans [0, 1]."""
    y = x ** (1.0 / max(s.gamma, 0.05))
    # Relevé des ombres : bosse maximale (s.shadows * 0.25) à x = 1/3, nulle à 0 et à 1.
    y += s.shadows * 0.25 * (27.0 / 4.0) * x * (1.0 - x) ** 2
    y = (y - 0.5) * s.contrast + 0.5
    y += s.brightness
    return y


def build_ramp(s: FilterSettings) -> RampList:
    channels: RampList = []
    for gain in (s.red, s.green, s.blue):
        values: list[int] = []
        prev = 0
        for i in range(256):
            y = tone_curve(i / 255.0, s) * gain
            v = int(round(min(1.0, max(0.0, y)) * 65535))
            v = max(v, prev)  # courbe monotone : jamais d'inversion de tons
            values.append(v)
            prev = v
        channels.append(values)
    return channels


def lut8(s: FilterSettings) -> list[list[int]]:
    """Même courbe en 8 bits, pour l'aperçu dans l'application."""
    return [[v >> 8 for v in ch] for ch in build_ramp(s)]


def linear_ramp() -> RampList:
    return [[i * 257 for i in range(256)] for _ in range(3)]


def list_displays() -> list[str]:
    names: list[str] = []
    i = 0
    while True:
        dev = _DISPLAY_DEVICEW()
        dev.cb = ctypes.sizeof(_DISPLAY_DEVICEW)
        if not _user32.EnumDisplayDevicesW(None, i, ctypes.byref(dev), 0):
            break
        if dev.StateFlags & _DISPLAY_DEVICE_ATTACHED_TO_DESKTOP:
            names.append(dev.DeviceName)
        i += 1
    return names


def _get_ramp(device: str) -> RampList | None:
    hdc = _gdi32.CreateDCW(device, None, None, None)
    if not hdc:
        return None
    try:
        ramp = _Ramp()
        if not _gdi32.GetDeviceGammaRamp(hdc, ctypes.byref(ramp)):
            return None
        return [list(ramp[c]) for c in range(3)]
    finally:
        _gdi32.DeleteDC(hdc)


def _set_ramp(device: str, values: RampList) -> bool:
    hdc = _gdi32.CreateDCW(device, None, None, None)
    if not hdc:
        return False
    try:
        ramp = _Ramp()
        for c in range(3):
            for i in range(256):
                ramp[c][i] = values[c][i]
        return bool(_gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(ramp)))
    finally:
        _gdi32.DeleteDC(hdc)


_ICM_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ICM"


def gamma_range_unlocked() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _ICM_KEY) as k:
            value, _ = winreg.QueryValueEx(k, "GdiIcmGammaRange")
            return int(value) >= 256
    except OSError:
        return False


def ensure_full_gamma_range() -> bool:
    """Autorise des courbes plus fortes (clé système, droits administrateur requis).
    La valeur d'origine est sauvegardée pour « Tout remettre d'origine »."""
    if gamma_range_unlocked():
        return True
    if "gamma_range" not in backup:
        original = None
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _ICM_KEY) as k:
                original, _ = winreg.QueryValueEx(k, "GdiIcmGammaRange")
        except OSError:
            pass
        backup.set("gamma_range", {"value": original})
    try:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, _ICM_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "GdiIcmGammaRange", 0, winreg.REG_DWORD, 256)
        return True
    except OSError:
        return False


def restore_gamma_range() -> None:
    saved = backup.get("gamma_range")
    if saved is None:
        return
    try:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, _ICM_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if saved.get("value") is None:
                try:
                    winreg.DeleteValue(k, "GdiIcmGammaRange")
                except OSError:
                    pass
            else:
                winreg.SetValueEx(k, "GdiIcmGammaRange", 0, winreg.REG_DWORD, int(saved["value"]))
        backup.delete("gamma_range")
    except OSError:
        pass


class DisplayFilter:
    """Applique / retire le filtre. Les rampes d'origine sont sauvegardées sur disque
    tant que le filtre peut être actif, pour pouvoir les remettre même après un crash."""

    def __init__(self) -> None:
        self.active = False
        self._desired: RampList | None = None
        self.originals: dict[str, RampList] = {}
        crashed = backup.get("gamma_original")
        if crashed:
            # L'appli s'est fermée brutalement avec le filtre actif : on remet l'écran d'origine.
            for dev, ramp in crashed.items():
                _set_ramp(dev, ramp)
            backup.delete("gamma_original")
        self._capture()

    def _capture(self) -> None:
        self.originals = {}
        for dev in list_displays():
            ramp = _get_ramp(dev)
            if ramp is not None:
                self.originals[dev] = ramp

    def apply(self, s: FilterSettings) -> tuple[bool, str]:
        if not self.originals:
            return False, "Aucun écran compatible détecté."
        if not self.active:
            backup.set("gamma_original", self.originals)
        ramp = build_ramp(s)
        failed = [dev for dev in self.originals if not _set_ramp(dev, ramp)]
        self._desired = ramp
        self.active = True
        if failed:
            unlocked = gamma_range_unlocked() or ensure_full_gamma_range()
            hint = (" Redémarre Windows pour autoriser des courbes plus fortes." if unlocked
                    else " Impossible d'écrire la clé système (droits administrateur ?).")
            return False, f"Windows a refusé la courbe sur {len(failed)} écran(s).{hint}"
        return True, "Filtre appliqué."

    def reassert(self) -> None:
        """Le pilote graphique peut réinitialiser la rampe (changement de mode d'affichage) :
        on remet la même courbe fixe si elle a été écrasée."""
        if not self.active or self._desired is None:
            return
        for dev in self.originals:
            if _get_ramp(dev) != self._desired:
                _set_ramp(dev, self._desired)

    def restore(self) -> None:
        if not self.active:
            return
        for dev, ramp in self.originals.items():
            _set_ramp(dev, ramp)
        self.active = False
        self._desired = None
        backup.delete("gamma_original")

    def reset_linear(self) -> None:
        """Secours : remet une courbe linéaire neutre sur tous les écrans."""
        for dev in list_displays():
            _set_ramp(dev, linear_ramp())
        self.active = False
        self._desired = None
        backup.delete("gamma_original")
        self._capture()
