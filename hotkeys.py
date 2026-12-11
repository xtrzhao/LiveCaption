"""Global hotkeys via Win32 RegisterHotKey."""
from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import Callable

log = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("lPrivate", wintypes.DWORD),
    ]


class HotkeyManager:
    def __init__(self):
        self._hwnd = 0
        self._handlers: dict[int, Callable[[], None]] = {}
        self._registered: list[int] = []
        self._ids = {"S": 0xB001, "P": 0xB002, "L": 0xB003, "O": 0xB004, "Q": 0xB005}

    def register(self, hwnd: int, bindings: dict[str, Callable[[], None]]) -> None:
        """bindings maps key names (S/P/L/O) to callbacks."""
        self._hwnd = int(hwnd)
        keys = {"S": 0x53, "P": 0x50, "L": 0x4C, "O": 0x4F, "Q": 0x51}
        # Ctrl+Alt+P/L/O are commonly used by browsers and emulators.  Only
        # show/hide keeps Ctrl+Alt; the others use Ctrl+Shift, then a third
        # fallback if that is also taken.
        modifiers = {
            "S": (MOD_CONTROL | MOD_ALT, "Ctrl+Alt+S"),
            "P": (MOD_CONTROL | MOD_SHIFT, "Ctrl+Shift+P"),
            "L": (MOD_CONTROL | MOD_SHIFT, "Ctrl+Shift+L"),
            "O": (MOD_CONTROL | MOD_SHIFT, "Ctrl+Shift+O"),
            "Q": (MOD_CONTROL | MOD_SHIFT, "Ctrl+Shift+Q"),
        }
        for name, callback in bindings.items():
            vk = keys.get(name.upper())
            if vk is None:
                continue
            mod, label = modifiers.get(name.upper(), (MOD_CONTROL | MOD_ALT, f"Ctrl+Alt+{name.upper()}"))
            choices = [(mod, label), (MOD_CONTROL | MOD_ALT | MOD_SHIFT, "Ctrl+Alt+Shift+" + name.upper())]
            hotkey_id = self._ids.get(name.upper())
            if hotkey_id is None:
                continue
            for choice_mod, choice_label in choices:
                if user32.RegisterHotKey(self._hwnd, hotkey_id, choice_mod | MOD_NOREPEAT, vk):
                    self._handlers[hotkey_id] = callback
                    self._registered.append(hotkey_id)
                    log.info("hotkey %s registered", choice_label)
                    break
                log.warning("cannot register %s (error %s)", choice_label, ctypes.get_last_error())

    def unregister(self) -> None:
        for hotkey_id in self._registered:
            try:
                user32.UnregisterHotKey(self._hwnd, hotkey_id)
            except Exception:
                pass
        self._registered.clear()
        self._handlers.clear()

    def handle_native(self, message) -> bool:
        """Called from the overlay's QWidget.nativeEvent for its HWND."""
        try:
            msg = MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                handler = self._handlers.get(int(msg.wParam))
                if handler:
                    handler()
                    return True
        except Exception:
            log.exception("hotkey message error")
        return False
