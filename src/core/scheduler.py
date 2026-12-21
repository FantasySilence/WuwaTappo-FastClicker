# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 基于单调时钟的绝对期限排期器         #
# =============================================== #

from __future__ import annotations

import threading
from enum import StrEnum

from core.clock import Clock


class WaitOutcome(StrEnum):
    # 到点、跳过（超过一个间隔）、被中断、严重超时（需要暂停）。
    DUE = "due"
    SKIPPED = "skipped"
    INTERRUPTED = "interrupted"
    SEVERE_OVERRUN = "severe_overrun"


class Scheduler:
    """第 ``slot`` 个预约槽的期限为 ``base_time + slot * interval``。

    期限始终从同一基准时间推算，不使用“睡完再累加”的方式，避免长任务漂移。
    """

    def __init__(
        self,
        clock: Clock,
        interval_seconds: float,
        *,
        severe_late_factor: float = 10.0,
        severe_late_min_seconds: float = 5.0,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        # 严重超时阈值取“间隔的若干倍”与“最小秒数”中的较大值。
        self._clock = clock
        self._interval = interval_seconds
        self._severe_late_factor = severe_late_factor
        self._severe_late_min_seconds = severe_late_min_seconds

    @property
    def interval_seconds(self) -> float:
        return self._interval

    @property
    def severe_late_threshold(self) -> float:
        # 间隔越长，允许的绝对超时也越长，避免长间隔任务被误判。
        return max(self._interval * self._severe_late_factor, self._severe_late_min_seconds)

    def deadline(self, base_time: float, slot: int) -> float:
        # 只做一次乘法，不使用累加，避免长时间运行产生漂移。
        return base_time + slot * self._interval

    def wait_for_slot(
        self,
        base_time: float,
        slot: int,
        wake: threading.Event,
    ) -> WaitOutcome:
        deadline = self.deadline(base_time, slot)
        late = self._clock.now() - deadline
        severe_threshold = self.severe_late_threshold

        # 先判断最严重的超时；其次跳过单个迟到槽，不连续补发。
        if late > severe_threshold:
            return WaitOutcome.SEVERE_OVERRUN
        if late > self._interval:
            return WaitOutcome.SKIPPED

        if late < 0:
            # 等待期间也能被暂停、停止、守卫或会话事件唤醒。
            waited = self._clock.wait(-late, wake)
            if not waited:
                return WaitOutcome.INTERRUPTED
            # 醒来后重新检查迟到程度，防止等待过程被系统卡顿拉长。
            late = self._clock.now() - deadline
            if late > severe_threshold:
                return WaitOutcome.SEVERE_OVERRUN
            if late > self._interval:
                return WaitOutcome.SKIPPED
        return WaitOutcome.DUE
