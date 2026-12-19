"""Окно CS2, захват экрана и клики мышью через WinAPI (без сторонних библиотек ввода)."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import mss
import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)

CS2_TITLE = "Counter-Strike 2"


def set_dpi_aware() -> None:
    """Без этого при масштабе Windows 125%/150% координаты кликов будут неверными."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def find_cs2_window() -> int | None:
    hwnd = user32.FindWindowW(None, CS2_TITLE)
    return hwnd or None


def is_foreground(hwnd: int) -> bool:
    return user32.GetForegroundWindow() == hwnd


def is_minimized(hwnd: int) -> bool:
    return bool(user32.IsIconic(hwnd))


def client_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Клиентская область окна в экранных координатах: (left, top, width, height)."""
    r = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(r)):
        return None
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    w, h = r.right - r.left, r.bottom - r.top
    if w < 100 or h < 100:
        return None
    return pt.x, pt.y, w, h


class Screen:
    def __init__(self):
        self._sct = mss.mss()

    def grab(self, rect: tuple[int, int, int, int]) -> np.ndarray:
        left, top, w, h = rect
        shot = self._sct.grab({"left": left, "top": top, "width": w, "height": h})
        return np.asarray(shot)[:, :, :3].copy()  # BGRA -> BGR


# ---------------------------------------------------------------- мышь

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("_pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send(flags: int, dx: int = 0, dy: int = 0) -> None:
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(dx, dy, 0, flags, 0, 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def move_to(x: int, y: int) -> None:
    vx, vy = user32.GetSystemMetrics(SM_XVIRTUALSCREEN), user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw, vh = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN), user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    nx = round((x - vx) * 65535 / max(1, vw - 1))
    ny = round((y - vy) * 65535 / max(1, vh - 1))
    _send(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny)


def click(x: int, y: int) -> None:
    """Клик левой кнопкой в экранных координатах. Сначала наводим курсор — меню CS2 реагирует на hover."""
    move_to(x, y)
    time.sleep(0.08)
    move_to(x + 1, y)
    time.sleep(0.05)
    _send(MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.06)
    _send(MOUSEEVENTF_LEFTUP)


# ---------------------------------------------------------------- клавиша остановки

def key_pressed(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def vk_from_name(name: str) -> int:
    name = name.strip().upper()
    if name.startswith("F") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return 0x70 + int(name[1:]) - 1
    named = {"PAUSE": 0x13, "SCROLLLOCK": 0x91, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23}
    if name in named:
        return named[name]
    raise ValueError(f"Неизвестная клавиша остановки: {name!r} (используй F1..F12, Pause, End, ...)")
