# ================================================= #
# @Author: Fantasy_Silence                          #
# @Time: 2026-12-22                                 #
# @IDE: Visual Studio Code & PyCharm                #
# @Python: 3.12.7                                   #
# ================================================= #
# @Description: 锁屏、会话、显示变化、空闲睡眠与定时精度控制 #
# ================================================= #

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

if sys.platform != "win32":
    raise ImportError("session_power 仅支持 Windows")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
_winmm = ctypes.WinDLL("winmm", use_last_error=True)

# 输入桌面、窗口消息与电源相关常量。
DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2
HWND_MESSAGE = ctypes.c_void_p(-3)
NOTIFY_FOR_THIS_SESSION = 0

WM_QUIT = 0x0012
WM_DISPLAYCHANGE = 0x007E
WM_WTSSESSION_CHANGE = 0x02B1

WTS_CONSOLE_DISCONNECT = 0x2
WTS_REMOTE_DISCONNECT = 0x4
WTS_SESSION_LOGOFF = 0x6
WTS_SESSION_LOCK = 0x7
WTS_SESSION_TERMINATE = 0xB

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

_user32.OpenInputDesktop.argtypes = [
    wintypes.DWORD,
    wintypes.BOOL,
    wintypes.DWORD,
]
_user32.OpenInputDesktop.restype = wintypes.HANDLE
_user32.CloseDesktop.argtypes = [wintypes.HANDLE]
_user32.CloseDesktop.restype = wintypes.BOOL
_user32.GetUserObjectInformationW.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_user32.GetUserObjectInformationW.restype = wintypes.BOOL
_kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
_kernel32.SetThreadExecutionState.restype = wintypes.DWORD
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = ctypes.c_void_p
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
_wtsapi32.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
_wtsapi32.WTSRegisterSessionNotification.restype = wintypes.BOOL
_wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
_wtsapi32.WTSUnRegisterSessionNotification.restype = wintypes.BOOL
_winmm.timeBeginPeriod.argtypes = [wintypes.UINT]
_winmm.timeBeginPeriod.restype = wintypes.UINT
_winmm.timeEndPeriod.argtypes = [wintypes.UINT]
_winmm.timeEndPeriod.restype = wintypes.UINT


def is_locked() -> bool:
    """当前输入桌面不是 Default 时，视为锁屏、安全桌面或会话断开。"""
    # 锁屏或安全桌面时，输入桌面的名字不再是 Default。
    desktop = _user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not desktop:
        return True
    try:
        needed = wintypes.DWORD(0)
        buffer = ctypes.create_unicode_buffer(256)
        ok = _user32.GetUserObjectInformationW(
            desktop,
            UOI_NAME,
            ctypes.cast(buffer, ctypes.c_void_p),
            ctypes.sizeof(buffer),
            ctypes.byref(needed),
        )
        if not ok:
            return True
        return buffer.value.strip().lower() != "default"
    finally:
        _user32.CloseDesktop(desktop)


def _virtual_screen_signature() -> tuple[int, int, int, int, int]:
    # 显示器数量或虚拟屏幕尺寸变化说明发生了显示设置变化。
    return (
        int(_user32.GetSystemMetrics(80)),  # SM_CMONITORS
        int(_user32.GetSystemMetrics(76)),  # SM_XVIRTUALSCREEN
        int(_user32.GetSystemMetrics(77)),  # SM_YVIRTUALSCREEN
        int(_user32.GetSystemMetrics(78)),  # SM_CXVIRTUALSCREEN
        int(_user32.GetSystemMetrics(79)),  # SM_CYVIRTUALSCREEN
    )


class SleepGuard:
    """任务运行期间防止空闲睡眠，并临时把 Windows 定时器分辨率提升到 1ms。"""

    def __init__(self) -> None:
        self._timer_resolution_active = False

    def acquire(self) -> bool:
        # ES_CONTINUOUS 让请求保持有效，ES_SYSTEM_REQUIRED 阻止空闲睡眠。
        sleep_ok = bool(_kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
        # 0.01 秒级任务依赖 1ms 等待精度；Windows 默认定时器粒度约为 15.6ms。
        if not self._timer_resolution_active:
            self._timer_resolution_active = int(_winmm.timeBeginPeriod(1)) == 0
        return sleep_ok

    def release(self) -> None:
        # 恢复系统默认定时器分辨率，并清除本线程之前设置的执行状态。
        if self._timer_resolution_active:
            _winmm.timeEndPeriod(1)
            self._timer_resolution_active = False
        _kernel32.SetThreadExecutionState(ES_CONTINUOUS)


# 窗口过程回调类型；同样需要保持引用，避免被 Python 回收。
_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.c_void_p,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", ctypes.c_void_p),
    ]


_user32.DefWindowProcW.argtypes = [
    ctypes.c_void_p,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
_user32.RegisterClassExW.restype = wintypes.ATOM
_user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
_user32.UnregisterClassW.restype = wintypes.BOOL
_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
]
_user32.CreateWindowExW.restype = ctypes.c_void_p
_user32.DestroyWindow.argtypes = [ctypes.c_void_p]
_user32.DestroyWindow.restype = wintypes.BOOL
_user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    ctypes.c_void_p,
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
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD

_CLASS_NAME = "WuwaTappoSupplementSessionWindow"


class SessionMonitor:
    """监听锁屏、会话断开和显示变化；失败时退回轮询。"""

    def __init__(self, on_interrupt: Callable[[str], None]) -> None:
        self._on_interrupt = on_interrupt
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._ok = False
        self._mode: str | None = None
        self._stop_event = threading.Event()
        self._proc: Any = None

    @property
    def active(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self) -> bool:
        # 优先使用隐藏消息窗口接收系统通知；失败时退回 0.5 秒轮询。
        if self.active:
            return True
        self._stop_event.clear()
        self._ready.clear()
        self._ok = False
        self._mode = "wts"
        self._proc = _WNDPROC(self._window_proc)
        thread = threading.Thread(target=self._run_wts, name="session-monitor", daemon=True)
        with self._lock:
            self._thread = thread
        thread.start()
        if self._ready.wait(2.0) and self._ok:
            return True
        # WTS 注册失败：清理线程，改用轮询检查锁屏和显示变化。
        self._stop_thread()
        self._mode = "poll"
        self._stop_event.clear()
        thread = threading.Thread(target=self._run_poll, name="session-poll", daemon=True)
        with self._lock:
            self._thread = thread
        thread.start()
        return True

    def stop(self) -> None:
        self._stop_thread()

    def _stop_thread(self) -> None:
        # 两种模式都通过停止事件或 WM_QUIT 让监听线程退出。
        with self._lock:
            thread = self._thread
            thread_id = self._thread_id
        if thread is None:
            return
        self._stop_event.set()
        if thread_id:
            _user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
        if thread is not threading.current_thread():
            thread.join(timeout=2.0)
        with self._lock:
            if self._thread is thread and not thread.is_alive():
                self._thread = None
                self._thread_id = 0

    def _dispatch(self, reason: str) -> None:
        try:
            self._on_interrupt(reason)
        except Exception:
            pass

    def _window_proc(
        self,
        hwnd: int,
        msg: int,
        w_param: int,
        l_param: int,
    ) -> int:
        # 隐藏窗口的消息过程只处理会话变化和显示变化通知。
        if msg == WM_WTSSESSION_CHANGE:
            code = int(w_param)
            if code == WTS_SESSION_LOCK:
                # 锁屏：通知控制器暂停，解锁后也不会自动继续。
                self._dispatch("session_locked")
            elif code in (
                WTS_CONSOLE_DISCONNECT,
                WTS_REMOTE_DISCONNECT,
                WTS_SESSION_LOGOFF,
                WTS_SESSION_TERMINATE,
            ):
                self._dispatch("session_disconnected")
            return 0
        if msg == WM_DISPLAYCHANGE:
            # 显示器或分辨率变化：暂停任务，等待用户确认后继续。
            self._dispatch("display_changed")
            return 0
        return int(_user32.DefWindowProcW(ctypes.c_void_p(hwnd), msg, w_param, l_param))

    def _run_wts(self) -> None:
        # 在独立线程创建消息窗口并注册 WTS 会话通知。
        thread_id = int(_kernel32.GetCurrentThreadId())
        with self._lock:
            self._thread_id = thread_id
        hinstance = _kernel32.GetModuleHandleW(None)
        cls = _WNDCLASSEXW()
        cls.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        cls.style = 0
        cls.lpfnWndProc = self._proc
        cls.hInstance = hinstance
        cls.lpszClassName = _CLASS_NAME
        atom = _user32.RegisterClassExW(ctypes.byref(cls))
        if not atom:
            # 窗口类注册失败时让 start() 走轮询回退。
            self._ok = False
            self._ready.set()
            return
        hwnd = _user32.CreateWindowExW(
            0,
            _CLASS_NAME,
            "WuwaTappoSupplementSession",
            0,
            0,
            0,
            0,
            0,
            HWND_MESSAGE,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            _user32.UnregisterClassW(_CLASS_NAME, hinstance)
            self._ok = False
            self._ready.set()
            return
        registered = bool(
            _wtsapi32.WTSRegisterSessionNotification(ctypes.c_void_p(hwnd), NOTIFY_FOR_THIS_SESSION)
        )
        if not registered:
            # WTS 注册失败时销毁临时窗口，并回退到轮询模式。
            _user32.DestroyWindow(ctypes.c_void_p(hwnd))
            _user32.UnregisterClassW(_CLASS_NAME, hinstance)
            self._ok = False
            self._ready.set()
            return
        self._ok = True
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while int(_user32.GetMessageW(ctypes.byref(msg), None, 0, 0)) > 0:
                continue
        finally:
            _wtsapi32.WTSUnRegisterSessionNotification(ctypes.c_void_p(hwnd))
            _user32.DestroyWindow(ctypes.c_void_p(hwnd))
            _user32.UnregisterClassW(_CLASS_NAME, hinstance)
            with self._lock:
                self._thread_id = 0

    def _run_poll(self) -> None:
        # 轮询模式：每 0.5 秒检查锁屏状态和虚拟屏幕尺寸变化。
        with self._lock:
            self._thread_id = int(_kernel32.GetCurrentThreadId())
        was_locked = False
        previous_signature = _virtual_screen_signature()
        try:
            while not self._stop_event.wait(0.5):
                locked = is_locked()
                if locked and not was_locked:
                    self._dispatch("session_locked")
                was_locked = locked
                signature = _virtual_screen_signature()
                if signature != previous_signature:
                    previous_signature = signature
                    self._dispatch("display_changed")
        finally:
            with self._lock:
                self._thread_id = 0
