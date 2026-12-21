# =================================================== #
# @Author: Fantasy_Silence                            #
# @Time: 2026-12-22                                   #
# @IDE: Visual Studio Code & PyCharm                  #
# @Python: 3.12.7                                     #
# =================================================== #
# @Description: 运行期低级鼠标钩子：拦截移出点击垫的指针 #
# =================================================== #

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

if sys.platform != "win32":
    raise ImportError("mouse_guard 仅支持 Windows")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_MOUSE_LL = 14
LLMHF_INJECTED = 0x1
WM_QUIT = 0x0012

# 低级鼠标钩子回调类型；必须保留 Python 回调对象引用，防止被回收。
HOOKPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.c_int,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class MSLLHOOKSTRUCT(ctypes.Structure):
    # 低级鼠标钩子的参数结构，pt 为物理屏幕坐标。
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_user32.SetWindowsHookExW.argtypes = [
    # 安装 WH_MOUSE_LL 钩子需要当前模块句柄和消息循环所在线程。
    ctypes.c_int,
    HOOKPROC,
    ctypes.c_void_p,
    wintypes.DWORD,
]
_user32.SetWindowsHookExW.restype = ctypes.c_void_p
_user32.CallNextHookEx.argtypes = [
    ctypes.c_void_p,
    ctypes.c_int,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_user32.CallNextHookEx.restype = ctypes.c_ssize_t
_user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
_user32.UnhookWindowsHookEx.restype = wintypes.BOOL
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
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = ctypes.c_void_p


class MouseGuard:
    """拦截试图移出点击垫的鼠标事件，并通过回调通知控制器暂停。

    守卫只安装在任务线程之外的消息线程中；正常暂停、结束或退出时都会卸载。
    进程被强制结束时，系统也会随进程销毁低级鼠标钩子。
    """

    def __init__(self, on_escape: Callable[[], None]) -> None:
        self._on_escape = on_escape
        self._lock = threading.Lock()
        self._rect: tuple[int, int, int, int] | None = None
        self._escape = False
        self._escape_reported = False
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hook: int | None = None
        self._installed = False
        self._start_error: str | None = None
        self._ready = threading.Event()
        self._proc: Any = None

    @property
    def escaped(self) -> bool:
        with self._lock:
            return self._escape

    @property
    def active(self) -> bool:
        with self._lock:
            return self._installed

    def update_rect(self, rect: tuple[int, int, int, int] | None) -> None:
        if rect is None:
            return
        with self._lock:
            self._rect = rect

    def start(self, rect: tuple[int, int, int, int]) -> bool:
        # 同一时间只允许一个守卫线程；重复启动只更新矩形。
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._rect = rect
                return True
            self._rect = rect
            self._escape = False
            self._escape_reported = False
            self._start_error = None
            self._installed = False
            self._ready.clear()
            # 在启动线程前创建回调对象，并一直保存在 self._proc 上。
            self._proc = HOOKPROC(self._hook_callback)
            thread = threading.Thread(target=self._run, name="mouse-guard", daemon=True)
            self._thread = thread
        thread.start()
        if not self._ready.wait(2.0):
            self.stop()
            return False
        if self._start_error is not None or not self._installed:
            self.stop()
            return False
        return True

    def stop(self) -> None:
        # 向钩子线程发送 WM_QUIT，等待消息循环退出后卸载钩子。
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
                self._hook = None
                self._installed = False

    def _hook_callback(
        self,
        n_code: int,
        w_param: int,
        l_param: int,
    ) -> int:
        # 钩子回调必须快速返回：这里只做位置判断、设置标志和唤醒事件。
        if n_code >= 0:
            try:
                info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                injected = bool(info.flags & LLMHF_INJECTED)
                # 忽略其他程序注入的事件，只拦截用户真实移动/点击。
                if not injected:
                    with self._lock:
                        rect = self._rect
                    if rect is not None:
                        x = int(info.pt.x)
                        y = int(info.pt.y)
                        inside = rect[0] <= x < rect[2] and rect[1] <= y < rect[3]
                        if not inside:
                            # 返回非零值表示拦截这次鼠标事件，指针不会移出垫子。
                            self._trigger_escape()
                            return 1
            except Exception:
                pass
        return int(_user32.CallNextHookEx(None, n_code, w_param, l_param))

    def _trigger_escape(self) -> None:
        # 只上报一次逃逸，避免钩子回调重复调用上层。
        with self._lock:
            self._escape = True
            if self._escape_reported:
                return
            self._escape_reported = True
        try:
            self._on_escape()
        except Exception:
            pass

    def _run(self) -> None:
        # 钩子线程：安装钩子后必须持续泵消息，直到收到 WM_QUIT。
        thread_id = int(_kernel32.GetCurrentThreadId())
        with self._lock:
            self._thread_id = thread_id
        hook = _user32.SetWindowsHookExW(
            WH_MOUSE_LL,
            self._proc,
            _kernel32.GetModuleHandleW(None),
            0,
        )
        if not hook:
            # 安装失败时记录错误并唤醒等待中的 start()。
            error = ctypes.get_last_error()
            with self._lock:
                self._start_error = f"SetWindowsHookExW 失败（错误 {error}）"
                self._installed = False
            self._ready.set()
            return
        with self._lock:
            self._hook = int(hook)
            self._installed = True
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while int(_user32.GetMessageW(ctypes.byref(msg), None, 0, 0)) > 0:
                continue
        finally:
            _user32.UnhookWindowsHookEx(ctypes.c_void_p(int(hook)))
            with self._lock:
                self._hook = None
                self._installed = False
                self._thread_id = 0
