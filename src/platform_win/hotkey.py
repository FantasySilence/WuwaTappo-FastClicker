# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 全局急停热键注册、解析与消息循环     #
# =============================================== #

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

if sys.platform != "win32":
    raise ImportError("hotkey 仅支持 Windows")

_user32 = ctypes.WinDLL("user32", use_last_error=True)

# RegisterHotKey 使用的修饰键与消息常量。
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x4D53

_user32.RegisterHotKey.argtypes = [
    wintypes.HWND,
    ctypes.c_int,
    wintypes.UINT,
    wintypes.UINT,
]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.UnregisterHotKey.restype = wintypes.BOOL
_user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
_user32.GetMessageW.restype = ctypes.c_int
_user32.PostThreadMessageW.argtypes = [
    wintypes.DWORD,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_user32.PostThreadMessageW.restype = wintypes.BOOL
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD


class HotkeyParseError(ValueError):
    """热键文本格式错误。"""

    pass


def parse_hotkey(text: str) -> tuple[int, int]:
    # 解析形如 Ctrl+Alt+X 的文本，返回 (修饰键掩码, 虚拟键码)。
    parts = [part.strip() for part in text.split("+") if part.strip()]
    if not parts:
        raise HotkeyParseError("热键不能为空")
    key = parts[-1].upper()
    modifiers = 0
    for part in parts[:-1]:
        # 只接受常见修饰键，避免输入难以预期的组合。
        name = part.upper()
        if name in ("CTRL", "CONTROL"):
            modifiers |= MOD_CONTROL
        elif name == "ALT":
            modifiers |= MOD_ALT
        elif name == "SHIFT":
            modifiers |= MOD_SHIFT
        elif name in ("WIN", "WINDOWS"):
            modifiers |= MOD_WIN
        else:
            raise HotkeyParseError(f"不支持的修饰键：{part}")
    if len(key) == 1 and ("A" <= key <= "Z" or "0" <= key <= "9"):
        vk = ord(key)
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        # VK_F1 为 0x70，依次递增到 VK_F24。
        vk = 0x70 + int(key[1:]) - 1
    else:
        raise HotkeyParseError(f"不支持的按键：{parts[-1]}")
    return modifiers | MOD_NOREPEAT, vk


class GlobalHotkey:
    """在独立消息线程里注册全局热键，回调只负责发出停止请求。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._error: str | None = None
        self._active = False
        self._modifiers = 0
        self._vk = 0
        self._callback: Callable[[], None] | None = None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._error

    def start(self, hotkey_text: str, callback: Callable[[], None]) -> bool:
        # 先解析文本；格式错误直接返回失败，不尝试注册。
        try:
            modifiers, vk = parse_hotkey(hotkey_text)
        except HotkeyParseError as exc:
            with self._lock:
                self._error = str(exc)
            return False
        if self.active:
            # 已有热键时先注销，避免同一 ID 注册冲突。
            self.stop()
        with self._lock:
            self._modifiers = modifiers
            self._vk = vk
            self._callback = callback
            self._error = None
            self._ready.clear()
            self._active = False
            thread = threading.Thread(target=self._run, name="global-hotkey", daemon=True)
            self._thread = thread
        thread.start()
        if not self._ready.wait(2.0):
            # 等待线程报告注册结果；超时视为失败并清理线程。
            self.stop()
            with self._lock:
                self._error = "注册全局热键线程未就绪"
            return False
        with self._lock:
            return self._active

    def stop(self) -> None:
        # 通过 WM_QUIT 让热键线程退出消息循环，再等待线程结束。
        with self._lock:
            thread = self._thread
            thread_id = self._thread_id
        if thread is None:
            return
        if thread_id:
            _user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
        if thread is not threading.current_thread():
            thread.join(timeout=2.0)
        with self._lock:
            if self._thread is thread and not thread.is_alive():
                self._thread = None
                self._active = False

    def _run(self) -> None:
        # 热键线程：注册成功后持续处理 WM_HOTKEY 消息。
        thread_id = int(_kernel32.GetCurrentThreadId())
        with self._lock:
            self._thread_id = thread_id
            modifiers = self._modifiers
            vk = self._vk
        ok = bool(_user32.RegisterHotKey(None, HOTKEY_ID, modifiers, vk))
        if not ok:
            # 热键已被其他程序占用或参数不被系统接受。
            error = ctypes.get_last_error()
            with self._lock:
                self._error = f"RegisterHotKey 失败（错误 {error}）"
                self._active = False
            self._ready.set()
            return
        with self._lock:
            self._active = True
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while int(_user32.GetMessageW(ctypes.byref(msg), None, 0, 0)) > 0:
                if msg.message == WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                    # 回调可能触发控制器停止；异常不能让消息循环退出。
                    with self._lock:
                        callback = self._callback
                    if callback is not None:
                        try:
                            callback()
                        except Exception:
                            pass
        finally:
            _user32.UnregisterHotKey(None, HOTKEY_ID)
            with self._lock:
                self._active = False
                self._thread_id = 0
