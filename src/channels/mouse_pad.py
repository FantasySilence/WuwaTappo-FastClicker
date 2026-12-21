# ====================================================== #
# @Author: Fantasy_Silence                               #
# @Time: 2026-12-22                                      #
# @IDE: Visual Studio Code & PyCharm                     #
# @Python: 3.12.7                                        #
# ====================================================== #
# @Description: 鼠标垫通道：落点保护、命中检查与鼠标守卫联动 #
# ====================================================== #

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from channels.base import InputBackend, SendResult
from domain import ChannelKind, StopReason
from platform_win.window_probe import PadState


class PadProbe(Protocol):
    """采集点击垫窗口事实的探针协议，测试可提供假实现。"""

    def inspect(self) -> PadState: ...


class MouseGuardLike(Protocol):
    """鼠标位置守卫的最小协议，便于在测试中替换为假守卫。"""

    def start(self, rect: tuple[int, int, int, int]) -> bool: ...

    def update_rect(self, rect: tuple[int, int, int, int] | None) -> None: ...

    def stop(self) -> None: ...


def _default_backend() -> InputBackend:
    # 延迟导入 Win32 输入接口，避免纯逻辑测试加载平台模块。
    from platform_win import input_send

    return input_send


def _default_guard_factory(on_escape: Callable[[], None]) -> MouseGuardLike:
    # 守卫只在鼠标垫通道运行期间存在，这里按需创建。
    from platform_win.mouse_guard import MouseGuard

    return MouseGuard(on_escape)


class MousePadChannel:
    """鼠标垫通道；每次发送前都确认落点在垫内且未被遮挡。"""

    kind = ChannelKind.MOUSE_PAD

    def __init__(
        self,
        probe: PadProbe,
        input_backend: InputBackend | None = None,
        guard_factory: Callable[[Callable[[], None]], MouseGuardLike] | None = None,
    ) -> None:
        self._probe = probe
        self._backend = input_backend or _default_backend()
        self._guard_factory = guard_factory or _default_guard_factory
        self._guard: MouseGuardLike | None = None
        self._wake: Callable[[], None] = lambda: None
        self._active = False
        self._runtime_failure: str | None = None

    def bind_wakeup(self, wake: Callable[[], None]) -> None:
        self._wake = wake

    def _on_escape(self) -> None:
        # 低级鼠标钩子回调只记录失败原因并唤醒控制器，不在回调中写盘。
        self._runtime_failure = StopReason.MOUSE_ESCAPED_PAD.value
        self._wake()

    @staticmethod
    def _evaluate(facts: PadState) -> SendResult:
        # 按“窗口存在 → 最小化/可见 → 光标位置 → 命中窗口”的顺序检查。
        if not facts.hwnd:
            return SendResult.failure("找不到点击垫窗口", StopReason.PAD_NOT_VISIBLE.value)
        if facts.minimized:
            return SendResult.failure("窗口已最小化", StopReason.WINDOW_MINIMIZED.value)
        if not facts.visible or facts.rect is None:
            return SendResult.failure("点击垫不可见", StopReason.PAD_NOT_VISIBLE.value)
        if facts.cursor is None:
            return SendResult.failure("无法获取鼠标位置", StopReason.CURSOR_OUTSIDE_PAD.value)
        left, top, right, bottom = facts.rect
        x, y = facts.cursor
        if not (left <= x < right and top <= y < bottom):
            # 光标不在垫内时绝对不能发送，避免点到后面的窗口。
            return SendResult.failure("光标不在点击垫内", StopReason.CURSOR_OUTSIDE_PAD.value)
        if facts.window_at_cursor != facts.hwnd:
            # WindowFromPoint 返回的不是点击垫本身，说明被其他窗口盖住了。
            return SendResult.failure("点击垫被其他窗口遮挡", StopReason.PAD_COVERED.value)
        return SendResult.success()

    def activate(self) -> SendResult:
        # 进入运行期前先验证垫子状态，再安装临时鼠标守卫。
        if self._active:
            return self.check_ready()
        facts = self._probe.inspect()
        ready = self._evaluate(facts)
        if not ready.ok:
            return ready
        assert facts.rect is not None
        guard = self._guard_factory(self._on_escape)
        if not guard.start(facts.rect):
            return SendResult.failure("鼠标位置守卫安装失败", StopReason.GUARD_FAILED.value)
        self._guard = guard
        self._active = True
        self._runtime_failure = None
        return SendResult.success()

    def check_ready(self) -> SendResult:
        # 发送前重新探测；垫子移动或窗口被遮挡都会在这里暴露。
        facts = self._probe.inspect()
        ready = self._evaluate(facts)
        if not ready.ok:
            return ready
        if self._guard is not None and facts.rect is not None:
            # 把最新的垫子矩形同步给鼠标守卫，拦截试图移出的指针。
            self._guard.update_rect(facts.rect)
        return SendResult.success()

    def send_once(self) -> SendResult:
        # 先检查再发送，确保一次只发送鼠标左键的完整按下与抬起。
        ready = self.check_ready()
        if not ready.ok:
            return ready
        result = self._backend.send_left_click()
        if not result.ok:
            return SendResult.failure(
                result.error or "发送鼠标左键失败",
                result.reason or StopReason.SEND_FAILED.value,
            )
        return SendResult.success()

    def poll_failure(self) -> str | None:
        # 运行期守卫上报的失败原因，由控制器轮询后触发暂停。
        return self._runtime_failure

    def deactivate(self) -> None:
        # 正常暂停、结束或退出时卸载守卫，让鼠标恢复自由。
        guard = self._guard
        self._guard = None
        self._active = False
        self._runtime_failure = None
        if guard is not None:
            guard.stop()
