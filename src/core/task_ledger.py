# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 发送额度账本：预留、结算与保守扣除   #
# =============================================== #

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from domain import LedgerInvariantError, TaskRecord, TaskStatus

DEFAULT_BATCH_SIZE = 10


class LedgerTaskStore(Protocol):
    """账本需要的最小存储接口，便于测试替换为内存实现。"""

    def reserve(self, task_id: int, reserved_upto: int) -> None: ...

    def settle(
        self,
        task_id: int,
        sent_count: int,
        *,
        status: TaskStatus,
        stop_reason: str | None = None,
        day: str | None = None,
    ) -> int: ...


def _today() -> str:
    # 每日统计按本地日期归属，避免跨时区或 UTC 日期错位。
    from datetime import datetime

    return datetime.now().astimezone().date().isoformat()


class TaskLedger:
    """内存中的发送进度与数据库已确认进度之间的桥梁。"""

    def __init__(
        self,
        store: LedgerTaskStore,
        task: TaskRecord,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
        day_provider: Callable[[], str] | None = None,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self._store = store
        self._task_id = task.id
        self._total = task.spec.total_count
        self._sent = task.sent_count
        self._confirmed = task.sent_count
        # 预留上限可能来自异常恢复：它表示崩溃前已经承诺出去的额度。
        self._reserved_upto = max(task.sent_count, task.reserved_upto)
        self._batch_size = batch_size
        self._day_provider = day_provider or _today

    @property
    def task_id(self) -> int:
        return self._task_id

    @property
    def total(self) -> int:
        return self._total

    @property
    def sent(self) -> int:
        return self._sent

    @property
    def remaining(self) -> int:
        return max(0, self._total - self._sent)

    @property
    def reserved_upto(self) -> int:
        return self._reserved_upto

    def ensure_reserved(self) -> bool:
        """确保下一次发送有已落盘的额度；返回是否还可以发送。"""
        # 额度仍在窗口内就直接允许发送，不反复写数据库。
        if self._sent >= self._total:
            return False
        if self._reserved_upto > self._sent:
            return True
        new_reserved = min(self._total, self._sent + self._batch_size)
        if new_reserved <= self._sent:
            return False
        # 先落盘预留，再发送，保证异常退出时不会超出原定总数。
        self._store.reserve(self._task_id, new_reserved)
        self._reserved_upto = new_reserved
        return True

    def record_sent(self) -> None:
        # 只有真正被系统接受的发送才调用这里；成功的按键/点击才会增加发送数。
        if self._sent >= self._total:
            raise LedgerInvariantError("发送数不能超过总次数")
        if self._sent >= self._reserved_upto:
            raise LedgerInvariantError("发送前没有可用的预留额度")
        self._sent += 1

    def checkpoint(self) -> None:
        """本批额度用完后写入一次磁盘，正常恢复时只丢一个很小的批次。"""
        # 达到目标次数时由控制器做最终结算，这里不重复写入。
        if self._sent > self._reserved_upto:
            raise LedgerInvariantError("已发送数不能超过已登记额度")
        if self._sent >= self._total:
            return
        if self._sent >= self._reserved_upto:
            # 满批结算：数据库确认数追上实际发送数，释放未用预留。
            self._store.settle(
                self._task_id,
                self._sent,
                status=TaskStatus.RUNNING,
                stop_reason=None,
                day=self._day_provider(),
            )
            self._confirmed = self._sent
            self._reserved_upto = self._sent

    def settle(self, status: TaskStatus, stop_reason: str | None = None) -> int:
        # 暂停、停止、完成、失败都走同一个结算入口，按实际发送量落盘。
        delta = self._store.settle(
            self._task_id,
            self._sent,
            status=status,
            stop_reason=stop_reason,
            day=self._day_provider(),
        )
        self._confirmed = self._sent
        self._reserved_upto = self._sent
        return delta
