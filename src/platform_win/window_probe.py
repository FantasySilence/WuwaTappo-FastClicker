# ================================================= #
# @Author: Fantasy_Silence                          #
# @Time: 2026-12-22                                 #
# @IDE: Visual Studio Code & PyCharm                #
# @Python: 3.12.7                                   #
# ================================================= #
# @Description: Win32 光标、窗口矩形、可见性与命中测试 #
# ================================================= #

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

_user32 = None
if sys.platform == "win32":
    # 统一声明 Win32 参数与返回类型，避免 64 位句柄被截断。
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND


def _require_user32() -> ctypes.WinDLL:
    # 非 Windows 平台调用这些函数时给出清晰错误，而不是属性错误。
    if _user32 is None:
        raise OSError("此功能仅支持 Windows")
    return _user32


def _hwnd_int(value: object) -> int:
    # ctypes 可能返回 None、int 或 c_void_p，这里统一转换成整数句柄。
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    raw = getattr(value, "value", None)
    return int(raw) if raw is not None else 0


def get_cursor_pos() -> tuple[int, int] | None:
    # 返回物理屏幕像素坐标；失败时返回 None。
    point = wintypes.POINT()
    if not _require_user32().GetCursorPos(ctypes.byref(point)):
        return None
    return int(point.x), int(point.y)


def window_from_point(x: int, y: int) -> int | None:
    # 用于确认光标所在的最上层窗口是否就是点击垫本身。
    hwnd = _require_user32().WindowFromPoint(wintypes.POINT(int(x), int(y)))
    value = _hwnd_int(hwnd)
    return value or None


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    # 返回 (left, top, right, bottom)，右/下边界不包含在矩形内。
    rect = wintypes.RECT()
    if not _require_user32().GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(rect)):
        return None
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def is_window(hwnd: int) -> bool:
    if not hwnd:
        return False
    return bool(_require_user32().IsWindow(ctypes.c_void_p(int(hwnd))))


def is_window_visible(hwnd: int) -> bool:
    if not hwnd:
        return False
    return bool(_require_user32().IsWindowVisible(ctypes.c_void_p(int(hwnd))))


def is_window_minimized(hwnd: int) -> bool:
    if not hwnd:
        return False
    return bool(_require_user32().IsIconic(ctypes.c_void_p(int(hwnd))))


def get_root_window(hwnd: int) -> int:
    # GA_ROOT 取顶层窗口，用来判断整个窗口是否被最小化。
    if not hwnd:
        return 0
    root = _require_user32().GetAncestor(ctypes.c_void_p(int(hwnd)), 2)  # GA_ROOT
    value = _hwnd_int(root)
    return value or int(hwnd)


@dataclass(frozen=True)
class PadState:
    """某一时刻点击垫的原生窗口事实，供通道层做命中判断。"""

    hwnd: int
    visible: bool
    minimized: bool
    rect: tuple[int, int, int, int] | None
    cursor: tuple[int, int] | None
    window_at_cursor: int | None


class Win32PadProbe:
    """采集点击垫的原生窗口状态。所有坐标均为 Win32 物理屏幕像素。"""

    def __init__(self, hwnd_provider: Callable[[], int]) -> None:
        self._hwnd_provider = hwnd_provider

    def inspect(self) -> PadState:
        # 句柄无效时直接返回一组空事实，通道层会据此暂停。
        hwnd = _hwnd_int(self._hwnd_provider())
        if not hwnd or not is_window(hwnd):
            return PadState(hwnd, False, False, None, None, None)
        root = get_root_window(hwnd)
        # 子窗口可见不代表主窗口未最小化，所以还要检查顶层窗口。
        visible = is_window_visible(hwnd) and not is_window_minimized(root)
        rect = get_window_rect(hwnd)
        cursor = get_cursor_pos()
        # 光标位于垫内时，WindowFromPoint 应返回点击垫自己的 HWND。
        window_at = window_from_point(*cursor) if cursor is not None else None
        return PadState(
            hwnd=hwnd,
            visible=visible,
            minimized=is_window_minimized(root),
            rect=rect,
            cursor=cursor,
            window_at_cursor=window_at,
        )
