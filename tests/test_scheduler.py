# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 绝对期限排期、晚到跳过与继续等待测试 #
# =============================================== #

from __future__ import annotations

import threading

import pytest
from fakes import FakeClock

from core.scheduler import Scheduler, WaitOutcome


def test_deadlines_are_absolute_from_base() -> None:
    # 每个预约槽的期限都应从基准时间一次算出，而不是累加。
    scheduler = Scheduler(FakeClock(), 0.1)
    base = 100.0
    deadlines = [scheduler.deadline(base, slot) for slot in range(5)]
    assert deadlines == pytest.approx([100.0, 100.1, 100.2, 100.3, 100.4])


def test_wait_for_slot_waits_until_deadline() -> None:
    # 未到期时等待到期限，返回 DUE。
    clock = FakeClock(start=9.95)
    scheduler = Scheduler(clock, 0.1)
    wake = threading.Event()
    assert scheduler.wait_for_slot(10.0, 0, wake) is WaitOutcome.DUE
    assert clock.now() == pytest.approx(10.0)


def test_late_within_one_interval_is_accepted() -> None:
    # 晚到不超过一个间隔仍允许发送。
    clock = FakeClock(start=10.08)
    scheduler = Scheduler(clock, 0.1)
    assert scheduler.wait_for_slot(10.0, 0, threading.Event()) is WaitOutcome.DUE


def test_late_more_than_interval_is_skipped() -> None:
    # 晚到超过一个间隔时跳过这个预约槽。
    clock = FakeClock(start=10.25)
    scheduler = Scheduler(clock, 0.1)
    assert scheduler.wait_for_slot(10.0, 0, threading.Event()) is WaitOutcome.SKIPPED


def test_severe_overrun_is_reported() -> None:
    # 严重超时交给控制器暂停，而不是继续追进度。
    clock = FakeClock(start=16.0)
    scheduler = Scheduler(clock, 0.1)
    assert scheduler.wait_for_slot(10.0, 0, threading.Event()) is WaitOutcome.SEVERE_OVERRUN


def test_interrupted_wait() -> None:
    # 唤醒事件被设置时必须中断等待。
    clock = FakeClock(start=9.0)
    scheduler = Scheduler(clock, 0.1)
    wake = threading.Event()
    wake.set()
    assert scheduler.wait_for_slot(10.0, 0, wake) is WaitOutcome.INTERRUPTED


def test_resume_waits_one_full_interval() -> None:
    # 继续任务从当前时刻重新等一个完整间隔。
    clock = FakeClock(start=50.0)
    scheduler = Scheduler(clock, 0.1)
    # 继续任务时不恢复旧时间表，而是从“现在 + 一个完整间隔”开始。
    base = clock.now() + 0.1
    assert scheduler.deadline(base, 0) == pytest.approx(50.1)
    assert scheduler.wait_for_slot(base, 0, threading.Event()) is WaitOutcome.DUE
    assert clock.now() == pytest.approx(50.1)
