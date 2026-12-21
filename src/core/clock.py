# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 可注入时钟协议与系统单调时钟实现     #
# =============================================== #

from __future__ import annotations

import threading
import time
from typing import Protocol


class Clock(Protocol):
    """控制器与调度器使用的时间源。测试可替换为假时钟。"""

    def now(self) -> float:
        """返回单调递增的秒数。"""
        ...

    def wait(self, seconds: float, cancel: threading.Event | None = None) -> bool:
        """最多等待 ``seconds`` 秒；被取消时返回 False。"""
        ...

    def sleep(self, seconds: float) -> None:
        """等待固定时长（用于校准等非任务流程）。"""
        ...


class SystemClock:
    """真实实现：用 perf_counter 计时，用 Event.wait 实现可中断等待。"""

    def now(self) -> float:
        # perf_counter 是单调时钟，不受系统时间被修改影响。
        return time.perf_counter()

    def wait(self, seconds: float, cancel: threading.Event | None = None) -> bool:
        # 没有取消事件时直接 sleep；有取消事件时由 Event 在超时前唤醒。
        delay = max(0.0, seconds)
        if cancel is not None:
            if cancel.is_set():
                return False
            return not cancel.wait(delay)
        time.sleep(delay)
        return True

    def sleep(self, seconds: float) -> None:
        # 校准等非任务流程不关心取消事件，使用简单 sleep 即可。
        time.sleep(max(0.0, seconds))
