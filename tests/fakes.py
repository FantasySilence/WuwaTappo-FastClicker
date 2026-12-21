# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 测试用假时钟、假通道、假存储与假热键 #
# =============================================== #

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

from channels.base import SendResult
from domain import ChannelKind, StopReason, TaskRecord, TaskSpec, TaskStatus


class FakeClock:
    """虚拟单调时钟：等待立即推进虚拟时间，让长任务测试瞬间完成。"""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start
        self._lock = threading.Lock()

    def now(self) -> float:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += seconds

    def wait(self, seconds: float, cancel: threading.Event | None = None) -> bool:
        with self._lock:
            if cancel is not None and cancel.is_set():
                return False
            self._now += max(0.0, seconds)
        return True

    def sleep(self, seconds: float) -> None:
        self.wait(seconds)


class FakeChannel:
    """可编程假通道：记录发送次数，并在指定尝试/发送时注入失败。"""

    def __init__(
        self,
        kind: ChannelKind = ChannelKind.HELPER_KEY,
        *,
        fail_attempts: set[int] | None = None,
        not_ready_attempts: set[int] | None = None,
        fail_activate: bool = False,
    ) -> None:
        self.kind = kind
        self.send_count = 0
        self.attempts = 0
        self.check_calls = 0
        self.activate_calls = 0
        self.deactivate_calls = 0
        self._fail_attempts = set(fail_attempts or ())
        self._not_ready_attempts = set(not_ready_attempts or ())
        self._fail_activate = fail_activate
        self._failure: str | None = None
        self._wake: Callable[[], None] = lambda: None
        self.on_send: Callable[[int], None] | None = None
        self.on_check: Callable[[int], None] | None = None
        self.activated = False
        self.fail_error = "发送失败"
        self.fail_reason = StopReason.SEND_FAILED.value

    def bind_wakeup(self, wake: Callable[[], None]) -> None:
        self._wake = wake

    def activate(self) -> SendResult:
        self.activate_calls += 1
        if self._fail_activate:
            return SendResult.failure("通道激活失败", StopReason.PAD_NOT_VISIBLE.value)
        self.activated = True
        return SendResult.success()

    def check_ready(self) -> SendResult:
        self.check_calls += 1
        if self.on_check is not None:
            self.on_check(self.attempts)
        next_attempt = self.attempts + 1
        if next_attempt in self._not_ready_attempts:
            return SendResult.failure("通道未就绪", StopReason.PAD_NOT_VISIBLE.value)
        return SendResult.success()

    def send_once(self) -> SendResult:
        # attempts 统计尝试次数，send_count 只统计真正成功的发送。
        self.attempts += 1
        if self.attempts in self._fail_attempts:
            return SendResult.failure(self.fail_error, self.fail_reason)
        self.send_count += 1
        if self.on_send is not None:
            self.on_send(self.send_count)
        return SendResult.success()

    def poll_failure(self) -> str | None:
        return self._failure

    def trigger_failure(self, reason: str) -> None:
        # 模拟鼠标守卫等异步来源上报失败，并通过唤醒回调通知控制器。
        self._failure = reason
        self._wake()

    def deactivate(self) -> None:
        self.deactivate_calls += 1
        self.activated = False
        self._failure = None


class FakeInputBackend:
    """假 Win32 输入后端，只记录调用，不向系统注入任何事件。"""

    def __init__(self) -> None:
        self.clicks = 0
        self.keys: list[int] = []
        self.fail_clicks = False
        self.fail_keys = False

    def send_left_click(self) -> SendResult:
        self.clicks += 1
        if self.fail_clicks:
            return SendResult.failure("点击失败", StopReason.SEND_FAILED.value)
        return SendResult.success()

    def send_key_press(self, vk: int) -> SendResult:
        self.keys.append(vk)
        if self.fail_keys:
            return SendResult.failure("按键失败", StopReason.SEND_FAILED.value)
        return SendResult.success()


def _now() -> str:
    # 与 SQLite 实现一致使用带时区的 ISO 时间字符串。
    return datetime.now().astimezone().isoformat(timespec="seconds")


class FakeTaskStore:
    """内存任务存储，行为与 SQLite TaskStore 的关键约束保持一致。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_id = 1
        self._tasks: dict[int, TaskRecord] = {}
        self._daily: dict[str, int] = {}

    def create_task(self, spec: TaskSpec, status: TaskStatus = TaskStatus.COUNTDOWN) -> TaskRecord:
        with self._lock:
            timestamp = _now()
            record = TaskRecord(
                id=self._next_id,
                spec=spec,
                status=status,
                created_at=timestamp,
                updated_at=timestamp,
            )
            self._next_id += 1
            self._tasks[record.id] = record
            return record

    def get_task(self, task_id: int) -> TaskRecord:
        with self._lock:
            if task_id not in self._tasks:
                raise LookupError(f"任务不存在: {task_id}")
            return self._tasks[task_id]

    def latest_resumable_task(self) -> TaskRecord | None:
        with self._lock:
            candidates = [
                task
                for task in self._tasks.values()
                if task.status in (TaskStatus.PAUSED, TaskStatus.COUNTDOWN, TaskStatus.RUNNING)
            ]
        if not candidates:
            return None
        return max(candidates, key=lambda task: task.id)

    def list_tasks(self, limit: int = 50) -> list[TaskRecord]:
        with self._lock:
            return sorted(self._tasks.values(), key=lambda task: task.id, reverse=True)[:limit]

    def update_status(
        self,
        task_id: int,
        status: TaskStatus,
        stop_reason: str | None = None,
    ) -> None:
        with self._lock:
            task = self._tasks[task_id]
            timestamp = _now()
            self._tasks[task_id] = replace(
                task,
                status=status,
                stop_reason=stop_reason,
                updated_at=timestamp,
                finished_at=timestamp if status.is_terminal else None,
            )

    def reserve(self, task_id: int, reserved_upto: int) -> None:
        # 只有运行中的任务才能扩展预留，且不能回退或超过总次数。
        with self._lock:
            task = self._tasks[task_id]
            if task.status is not TaskStatus.RUNNING:
                raise RuntimeError("任务不在运行状态，不能预留额度")
            if reserved_upto > task.spec.total_count or reserved_upto < task.sent_count:
                raise RuntimeError("预留额度无效")
            if reserved_upto < task.reserved_upto:
                raise RuntimeError("预留额度不能回退")
            self._tasks[task_id] = replace(
                task,
                reserved_upto=reserved_upto,
                updated_at=_now(),
            )

    def settle(
        self,
        task_id: int,
        sent_count: int,
        *,
        status: TaskStatus,
        stop_reason: str | None = None,
        day: str | None = None,
    ) -> int:
        # 结算时把预留额度收束到实际发送数，并累计当天的增量。
        with self._lock:
            task = self._tasks[task_id]
            if task.status.is_terminal:
                raise RuntimeError("任务已结束，不能再次结算")
            if sent_count < task.sent_count or sent_count > task.spec.total_count:
                raise RuntimeError("结算数量无效")
            delta = sent_count - task.sent_count
            timestamp = _now()
            self._tasks[task_id] = replace(
                task,
                sent_count=sent_count,
                reserved_upto=sent_count,
                status=status,
                stop_reason=stop_reason,
                updated_at=timestamp,
                finished_at=timestamp if status.is_terminal else None,
            )
            if delta > 0:
                day = day or datetime.now().astimezone().date().isoformat()
                self._daily[day] = self._daily.get(day, 0) + delta
            return delta

    def recover_interrupted(self) -> list[TaskRecord]:
        # 模拟异常退出后的保守恢复：已登记但未确认的额度按已用处理。
        with self._lock:
            recovered: list[TaskRecord] = []
            for task_id, task in list(self._tasks.items()):
                if task.status not in (
                    TaskStatus.RUNNING,
                    TaskStatus.COUNTDOWN,
                    TaskStatus.PAUSED,
                ):
                    continue
                baseline = max(task.sent_count, task.reserved_upto)
                deduction = baseline - task.sent_count
                reason = task.stop_reason
                if task.status in (TaskStatus.RUNNING, TaskStatus.COUNTDOWN) or deduction > 0:
                    reason = StopReason.RESTORED.value
                recovered_task = replace(
                    task,
                    status=TaskStatus.PAUSED,
                    sent_count=baseline,
                    reserved_upto=baseline,
                    conservative_deduction=task.conservative_deduction + deduction,
                    stop_reason=reason,
                    updated_at=_now(),
                    finished_at=None,
                )
                self._tasks[task_id] = recovered_task
                recovered.append(recovered_task)
            return recovered

    def today_sent(self, day: str | None = None) -> int:
        day = day or datetime.now().astimezone().date().isoformat()
        with self._lock:
            return self._daily.get(day, 0)


class FakeHotkey:
    """假全局热键：记录注册文本和回调，方便界面测试触发急停。"""

    def __init__(self) -> None:
        self.active = False
        self.last_error: str | None = None
        self.callback: Callable[[], None] | None = None
        self.started: list[str] = []

    def start(self, hotkey_text: str, callback: Callable[[], None]) -> bool:
        self.active = True
        self.callback = callback
        self.started.append(hotkey_text)
        return True

    def stop(self) -> None:
        self.active = False


class FakeSleepGuard:
    """假防休眠守卫：只统计 acquire/release 调用次数。"""

    def __init__(self) -> None:
        self.acquire_calls = 0
        self.release_calls = 0

    def acquire(self) -> bool:
        self.acquire_calls += 1
        return True

    def release(self) -> None:
        self.release_calls += 1
