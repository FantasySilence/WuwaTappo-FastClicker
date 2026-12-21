# ================================================ #
# @Author: Fantasy_Silence                         #
# @Time: 2026-12-22                                #
# @IDE: Visual Studio Code & PyCharm               #
# @Python: 3.12.7                                  #
# ================================================ #
# @Description: 辅助键通道：少用功能键的完整按下与抬起 #
# ================================================ #

from __future__ import annotations

from collections.abc import Callable

from channels.base import InputBackend, SendResult
from domain import DEFAULT_HELPER_KEY, ChannelKind, StopReason

# F13–F24 等少用功能键的虚拟键码。
HELPER_KEY_VK: dict[str, int] = {
    "F13": 0x7C,
    "F14": 0x7D,
    "F15": 0x7E,
    "F16": 0x7F,
    "F17": 0x80,
    "F18": 0x81,
    "F19": 0x82,
    "F20": 0x83,
    "F21": 0x84,
    "F22": 0x85,
    "F23": 0x86,
    "F24": 0x87,
    "PAUSE": 0x13,
    "SCROLLLOCK": 0x91,
}

HELPER_KEY_NAMES: tuple[str, ...] = tuple(HELPER_KEY_VK.keys())


def resolve_helper_key(name: str) -> int | None:
    # 统一大写并去掉空白，未知键返回 None，由通道层给出失败原因。
    return HELPER_KEY_VK.get(name.strip().upper())


def _default_backend() -> InputBackend:
    # 延迟导入 Win32 模块，让纯逻辑测试可以注入假后端。
    from platform_win import input_send

    return input_send


class HelperKeyChannel:
    """辅助键通道；每个键名独立校准，不占用鼠标和焦点。"""

    kind = ChannelKind.HELPER_KEY

    def __init__(
        self,
        key_name: str = DEFAULT_HELPER_KEY,
        input_backend: InputBackend | None = None,
    ) -> None:
        self.key_name = key_name.strip().upper()
        self._vk = resolve_helper_key(self.key_name)
        self._backend = input_backend or _default_backend()
        self._wake: Callable[[], None] = lambda: None

    @property
    def vk(self) -> int | None:
        return self._vk

    def bind_wakeup(self, wake: Callable[[], None]) -> None:
        self._wake = wake

    def activate(self) -> SendResult:
        return self.check_ready()

    def check_ready(self) -> SendResult:
        # 仅检查键名是否受支持；系统是否接受事件由 send_once 的返回值判断。
        if self._vk is None:
            return SendResult.failure(
                f"不支持的辅助键：{self.key_name}",
                StopReason.HELPER_KEY_UNSUPPORTED.value,
            )
        return SendResult.success()

    def send_once(self) -> SendResult:
        # 只发送该键的按下和抬起，绝不附加 Ctrl/Alt/Shift 等修饰键。
        ready = self.check_ready()
        if not ready.ok or self._vk is None:
            return ready
        result = self._backend.send_key_press(self._vk)
        if not result.ok:
            return SendResult.failure(
                result.error or f"{self.key_name} 发送失败",
                result.reason or StopReason.SEND_FAILED.value,
            )
        return SendResult.success()

    def poll_failure(self) -> str | None:
        # 辅助键通道没有运行期异步失败源。
        return None

    def deactivate(self) -> None:
        return None
