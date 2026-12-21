# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 通道协议、输入后端协议与发送结果类型 #
# =============================================== #

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from domain import ChannelKind


@dataclass(frozen=True)
class SendResult:
    """一次通道检查或发送的结果；reason 对应 StopReason 的值。"""

    ok: bool
    error: str | None = None
    reason: str | None = None

    @staticmethod
    def success() -> SendResult:
        return SendResult(ok=True)

    @staticmethod
    def failure(error: str, reason: str | None = None) -> SendResult:
        return SendResult(ok=False, error=error, reason=reason)


class InputBackend(Protocol):
    """由 platform_win.input_send 提供的系统输入接口。"""

    def send_left_click(self) -> SendResult: ...

    def send_key_press(self, vk: int) -> SendResult: ...


class Channel(Protocol):
    """任务控制器只依赖这组小协议，不关心具体是鼠标还是键盘。"""

    kind: ChannelKind

    # 绑定控制器的唤醒事件，供鼠标守卫等异步来源通知任务线程。
    def bind_wakeup(self, wake: Callable[[], None]) -> None: ...

    # 进入运行阶段：鼠标垫通道在这里安装运行期守卫。
    def activate(self) -> SendResult: ...

    # 发送前检查：点击垫是否可见、未被遮挡、指针是否在垫内等。
    def check_ready(self) -> SendResult: ...

    # 发送一次完整动作；辅助键发送按下加抬起，鼠标发送左键按下加抬起。
    def send_once(self) -> SendResult: ...

    # 返回运行时异步失败原因（例如鼠标试图移出点击垫）。
    def poll_failure(self) -> str | None: ...

    # 离开运行阶段：卸载守卫，释放运行期资源。
    def deactivate(self) -> None: ...
