"""Saturation des couleurs (« vibrance ») via le pilote AMD (bibliothèque ADL officielle).

C'est le même réglage que « Couleur personnalisée > Saturation » dans AMD Software
(équivalent AMD de la Digital Vibrance NVIDIA). Il s'applique à l'écran entier,
le jeu n'est pas touché. 100 = neutre, jusqu'à 200 = très saturé.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from .store import backup

ADL_OK = 0
ADL_DISPLAY_COLOR_SATURATION = 1 << 2
_CONNECTED, _MAPPED = 0x1, 0x2


class _ADLDisplayID(ctypes.Structure):
    _fields_ = [("iDisplayLogicalIndex", ctypes.c_int), ("iDisplayPhysicalIndex", ctypes.c_int),
                ("iDisplayLogicalAdapterIndex", ctypes.c_int), ("iDisplayPhysicalAdapterIndex", ctypes.c_int)]


class _ADLDisplayInfo(ctypes.Structure):
    _fields_ = [("displayID", _ADLDisplayID), ("iDisplayControllerIndex", ctypes.c_int),
                ("strDisplayName", ctypes.c_char * 256), ("strDisplayManufacturerName", ctypes.c_char * 256),
                ("iDisplayType", ctypes.c_int), ("iDisplayOutputType", ctypes.c_int),
                ("iDisplayConnector", ctypes.c_int), ("iDisplayInfoMask", ctypes.c_int),
                ("iDisplayInfoValue", ctypes.c_int)]


_MALLOC = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_int)
_crt = ctypes.CDLL("msvcrt")
_crt.malloc.argtypes = [ctypes.c_size_t]
_crt.malloc.restype = ctypes.c_void_p
_crt.free.argtypes = [ctypes.c_void_p]


@_MALLOC
def _adl_malloc(size: int):
    return _crt.malloc(size)


class AmdColor:
    """Pilote la saturation de chaque écran branché sur une carte AMD."""

    def __init__(self) -> None:
        self.available = False
        self.targets: list[tuple[int, int, str]] = []  # (adaptateur, écran, nom)
        self.range = (0, 200, 100)  # min, max, défaut
        self.originals: dict[str, int] = {}
        self.active = False
        self._ctx = ctypes.c_void_p()
        try:
            self._adl = ctypes.WinDLL("atiadlxx.dll")
        except OSError:
            return
        if self._adl.ADL2_Main_Control_Create(_adl_malloc, 1, ctypes.byref(self._ctx)) != ADL_OK:
            return
        self._discover()
        self.available = bool(self.targets)
        if not self.available:
            return
        crashed = backup.get("amd_saturation_original")
        if crashed:  # l'appli s'est fermée avec la saturation modifiée : on remet l'origine
            for key, val in crashed.items():
                a, d = map(int, key.split(":"))
                self._set(a, d, int(val))
            backup.delete("amd_saturation_original")
        for a, d, _ in self.targets:
            cur = self._get(a, d)
            if cur is not None:
                self.originals[f"{a}:{d}"] = cur[0]
                self.range = (cur[2], cur[3], cur[1])

    def _discover(self) -> None:
        n = ctypes.c_int(0)
        if self._adl.ADL2_Adapter_NumberOfAdapters_Get(self._ctx, ctypes.byref(n)) != ADL_OK:
            return
        seen: set[tuple[int, int]] = set()
        for adapter in range(n.value):
            count = ctypes.c_int(0)
            info = ctypes.POINTER(_ADLDisplayInfo)()
            if self._adl.ADL2_Display_DisplayInfo_Get(self._ctx, adapter, ctypes.byref(count),
                                                      ctypes.byref(info), 0) != ADL_OK:
                continue
            try:
                for i in range(count.value):
                    di = info[i]
                    if (di.iDisplayInfoValue & (_CONNECTED | _MAPPED)) != (_CONNECTED | _MAPPED):
                        continue
                    key = (di.displayID.iDisplayLogicalAdapterIndex, di.displayID.iDisplayLogicalIndex)
                    if key in seen or self._get(*key) is None:
                        continue
                    seen.add(key)
                    self.targets.append((key[0], key[1], di.strDisplayName.decode(errors="replace")))
            finally:
                if info:
                    _crt.free(ctypes.cast(info, ctypes.c_void_p))

    def _get(self, adapter: int, display: int):
        cur, dflt, mn, mx, step = (ctypes.c_int() for _ in range(5))
        rc = self._adl.ADL2_Display_Color_Get(self._ctx, adapter, display, ADL_DISPLAY_COLOR_SATURATION,
                                              ctypes.byref(cur), ctypes.byref(dflt), ctypes.byref(mn),
                                              ctypes.byref(mx), ctypes.byref(step))
        return (cur.value, dflt.value, mn.value, mx.value) if rc == ADL_OK else None

    def _set(self, adapter: int, display: int, value: int) -> bool:
        return self._adl.ADL2_Display_Color_Set(self._ctx, adapter, display,
                                                ADL_DISPLAY_COLOR_SATURATION, int(value)) == ADL_OK

    def current(self) -> list[int]:
        return [c[0] for a, d, _ in self.targets if (c := self._get(a, d))]

    def apply(self, value: int) -> bool:
        if not self.available:
            return False
        lo, hi, _ = self.range
        value = max(lo, min(hi, int(value)))
        if not self.active:
            backup.set("amd_saturation_original", self.originals)
        ok = all(self._set(a, d, value) for a, d, _ in self.targets)
        self.active = True
        return ok

    def restore(self) -> None:
        if not self.active:
            return
        for a, d, _ in self.targets:
            orig = self.originals.get(f"{a}:{d}")
            if orig is not None:
                self._set(a, d, orig)
        self.active = False
        backup.delete("amd_saturation_original")
