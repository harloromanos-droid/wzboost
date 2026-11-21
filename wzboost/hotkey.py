"""Raccourci clavier global (RegisterHotKey de Windows, sans hook clavier)."""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
VK_F9 = 0x78
VK_F10 = 0x79

_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


class GlobalHotkey:
    def __init__(self, modifiers: int, vk: int, callback: Callable[[], None]) -> None:
        self.modifiers, self.vk, self.callback = modifiers | MOD_NOREPEAT, vk, callback
        self.registered = False
        self._tid = 0
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> bool:
        self._thread.start()
        self._ready.wait(2)
        return self.registered

    def _loop(self) -> None:
        self._tid = _kernel32.GetCurrentThreadId()
        self.registered = bool(_user32.RegisterHotKey(None, 1, self.modifiers, self.vk))
        self._ready.set()
        if not self.registered:
            return
        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                try:
                    self.callback()
                except Exception:
                    pass
        _user32.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        if self._tid:
            _user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
