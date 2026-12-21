# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 两条通道各自的 10 次计数校准流程     #
# =============================================== #

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from channels.base import Channel

# 校准固定发送 10 次，间隔 0.1 秒，发送后等待 2 秒再由用户核对 Tappo 累计数。
CALIBRATION_COUNT = 10
CALIBRATION_INTERVAL_SECONDS = 0.1
CALIBRATION_SETTLE_SECONDS = 2.0


@dataclass(frozen=True)
class CalibrationSendOutcome:
    """校准样本发送结果；是否通过由用户核对后写入设置。"""

    sent: int
    ok: bool
    error: str | None = None
    reason: str | None = None


def send_calibration_samples(
    channel: Channel,
    sleep: Callable[[float], None],
    *,
    count: int = CALIBRATION_COUNT,
    interval_seconds: float = CALIBRATION_INTERVAL_SECONDS,
) -> CalibrationSendOutcome:
    # 每次发送前都重新检查通道，失败时停止后续样本，避免继续发送。
    sent = 0
    for index in range(count):
        ready = channel.check_ready()
        if not ready.ok:
            return CalibrationSendOutcome(sent, False, ready.error, ready.reason)
        result = channel.send_once()
        if not result.ok:
            return CalibrationSendOutcome(sent, False, result.error, result.reason)
        sent += 1
        if index < count - 1:
            sleep(interval_seconds)
    return CalibrationSendOutcome(sent, True)


def calibrate_channel(
    channel: Channel,
    sleep: Callable[[float], None],
    *,
    count: int = CALIBRATION_COUNT,
) -> CalibrationSendOutcome:
    """发送样本并等待两秒，之后由用户核对 Tappo 累计数是否增加 10。"""
    # 发送失败时不额外等待，直接把失败原因交给界面显示。
    outcome = send_calibration_samples(channel, sleep, count=count)
    if outcome.ok:
        sleep(CALIBRATION_SETTLE_SECONDS)
    return outcome
