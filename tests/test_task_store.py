# ==================================================== #
# @Author: Fantasy_Silence                             #
# @Time: 2026-12-22                                    #
# @IDE: Visual Studio Code & PyCharm                   #
# @Python: 3.12.7                                      #
# ==================================================== #
# @Description: SQLite 预留、结算、异常恢复与每日统计测试 #
# ==================================================== #

from __future__ import annotations

from pathlib import Path

import pytest

from domain import ChannelKind, StopReason, TaskSpec, TaskStatus
from storage.task_store import (
    LedgerInvariantError,
    ReservationError,
    TaskStore,
)

DAY = "2026-12-21"


@pytest.fixture()
def store(tmp_path: Path) -> TaskStore:
    # 每个测试使用独立的临时 SQLite 数据库。
    return TaskStore(tmp_path / "tasks.db")


def make_spec(total: int = 100, interval_ms: int = 100) -> TaskSpec:
    return TaskSpec(total_count=total, interval_ms=interval_ms, channel=ChannelKind.HELPER_KEY)


def test_reserve_then_settle_and_daily_count(store: TaskStore) -> None:
    # 预留、按实际发送量结算和每日统计累加都应在一个流程里验证。
    task = store.create_task(make_spec(), TaskStatus.RUNNING)
    store.reserve(task.id, 10)
    assert store.get_task(task.id).reserved_upto == 10

    delta = store.settle(
        task.id,
        4,
        status=TaskStatus.PAUSED,
        stop_reason=StopReason.USER_PAUSED.value,
        day=DAY,
    )
    assert delta == 4
    settled = store.get_task(task.id)
    assert settled.status is TaskStatus.PAUSED
    assert settled.sent_count == 4
    assert settled.reserved_upto == 4
    assert store.today_sent(DAY) == 4

    store.update_status(task.id, TaskStatus.RUNNING, None)
    store.reserve(task.id, 15)
    delta = store.settle(
        task.id,
        9,
        status=TaskStatus.COMPLETED,
        stop_reason=StopReason.COMPLETED.value,
        day=DAY,
    )
    assert delta == 5
    assert store.today_sent(DAY) == 9
    assert store.latest_resumable_task() is None


def test_recover_interrupted_is_conservative_and_idempotent(store: TaskStore) -> None:
    # 预留后崩溃：恢复为暂停，保守扣除已登记额度；重复恢复不能重复扣除。
    task = store.create_task(make_spec(total=100), TaskStatus.RUNNING)
    store.reserve(task.id, 10)
    # 模拟进程在预留之后、确认发送数之前退出。
    recovered = store.recover_interrupted()
    assert [record.id for record in recovered] == [task.id]
    record = store.get_task(task.id)
    assert record.status is TaskStatus.PAUSED
    assert record.sent_count == 10
    assert record.reserved_upto == 10
    assert record.conservative_deduction == 10
    assert record.stop_reason == StopReason.RESTORED.value
    assert store.today_sent(DAY) == 0

    store.recover_interrupted()
    record = store.get_task(task.id)
    assert record.conservative_deduction == 10
    assert store.latest_resumable_task() is not None


def test_completed_task_is_not_recovered(store: TaskStore) -> None:
    # 终态任务不应被恢复流程重新变成可继续状态。
    task = store.create_task(make_spec(total=10), TaskStatus.RUNNING)
    store.reserve(task.id, 10)
    store.settle(task.id, 10, status=TaskStatus.COMPLETED, stop_reason="completed", day=DAY)
    assert store.recover_interrupted() == []
    assert store.latest_resumable_task() is None
    assert store.get_task(task.id).status is TaskStatus.COMPLETED


def test_reserve_requires_running_and_valid_range(store: TaskStore) -> None:
    # 非运行状态、超过总量或负数预留都必须被拒绝。
    task = store.create_task(make_spec(total=10), TaskStatus.COUNTDOWN)
    with pytest.raises(ReservationError):
        store.reserve(task.id, 5)
    store.update_status(task.id, TaskStatus.RUNNING, None)
    with pytest.raises(ReservationError):
        store.reserve(task.id, 11)
    with pytest.raises(ReservationError):
        store.reserve(task.id, -1)


def test_settle_rejects_overshoot_and_backwards(store: TaskStore) -> None:
    # 结算量不能超过总次数，也不能小于已经确认过的发送数。
    task = store.create_task(make_spec(total=10), TaskStatus.RUNNING)
    store.reserve(task.id, 5)
    with pytest.raises(LedgerInvariantError):
        store.settle(task.id, 11, status=TaskStatus.COMPLETED, day=DAY)
    store.settle(task.id, 5, status=TaskStatus.RUNNING, day=DAY)
    with pytest.raises(LedgerInvariantError):
        store.settle(task.id, 4, status=TaskStatus.PAUSED, day=DAY)
