# ========================================================== #
# @Author: Fantasy_Silence                                   #
# @Time: 2026-12-22                                          #
# @IDE: Visual Studio Code & PyCharm                         #
# @Python: 3.12.7                                            #
# ========================================================== #
# @Description: 任务控制器：倒计时、运行、暂停、继续、停止与恢复 #
# ========================================================== #

from __future__ import annotations

import logging
import math
import threading
from collections import deque
from collections.abc import Callable
from typing import Protocol

from channels.base import Channel
from core.clock import Clock
from core.scheduler import Scheduler, WaitOutcome
from core.task_ledger import LedgerTaskStore, TaskLedger
from domain import StopReason, TaskProgress, TaskRecord, TaskSpec, TaskStatus

logger = logging.getLogger(__name__)


class SleepGuardLike(Protocol):
    """防空闲睡眠的最小接口；测试时可用空实现替代。"""

    def acquire(self) -> object: ...

    def release(self) -> None: ...


class ControllerStore(LedgerTaskStore, Protocol):
    def update_status(
        self,
        task_id: int,
        status: TaskStatus,
        stop_reason: str | None = None,
    ) -> None: ...


class TaskController:
    """单个任务的状态机与工作线程入口。"""

    def __init__(
        self,
        *,
        clock: Clock,
        store: ControllerStore,
        task: TaskRecord,
        channel: Channel,
        countdown_seconds: float = 3.0,
        batch_size: int = 10,
        progress_interval_seconds: float = 0.1,
        severe_late_factor: float = 10.0,
        severe_late_min_seconds: float = 5.0,
        day_provider: Callable[[], str] | None = None,
        session_check: Callable[[], str | None] | None = None,
        sleep_guard: SleepGuardLike | None = None,
        on_progress: Callable[[TaskProgress], None] | None = None,
        on_state: Callable[[TaskStatus, str | None, str], None] | None = None,
    ) -> None:
        self._clock = clock
        self._store = store
        self._task_id = task.id
        # 任务参数在创建时固定；运行中只允许暂停、继续或停止。
        self._spec: TaskSpec = task.spec
        self._channel = channel
        self._ledger = TaskLedger(store, task, batch_size=batch_size, day_provider=day_provider)
        self._scheduler = Scheduler(
            clock,
            self._spec.interval_seconds,
            severe_late_factor=severe_late_factor,
            severe_late_min_seconds=severe_late_min_seconds,
        )
        self._countdown_seconds = countdown_seconds
        self._progress_interval_seconds = progress_interval_seconds
        self._session_check = session_check
        self._sleep_guard = sleep_guard
        self._on_progress = on_progress
        self._on_state = on_state

        self._lock = threading.RLock()
        self._transition_lock = threading.RLock()
        # 命令、鼠标守卫和会话监听都通过这只事件唤醒等待中的工作线程。
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = task.status
        self._pending_pause: tuple[str, str] | None = None
        self._pending_stop: tuple[str, str] | None = None
        self._channel_active = False
        self._sleep_acquired = False
        self._active_since: float | None = None
        self._elapsed_accumulated = 0.0
        self._send_times: deque[float] = deque(maxlen=101)
        self._skipped_slots = 0
        self._compensated_slots = 0
        self._last_progress_emit = -math.inf

        # 鼠标守卫在运行期上报“鼠标试图离开点击垫”时，也能唤醒控制器。
        self._channel.bind_wakeup(self._wake.set)

    @property
    def task_id(self) -> int:
        return self._task_id

    @property
    def spec(self) -> TaskSpec:
        return self._spec

    @property
    def status(self) -> TaskStatus:
        with self._lock:
            return self._state

    @property
    def ledger(self) -> TaskLedger:
        return self._ledger

    def start(self) -> None:
        # 新任务必须先倒计时；倒计时期间通道尚未激活，不会发送任何输入。
        with self._transition_lock:
            with self._lock:
                if self._thread is not None and self._thread.is_alive():
                    raise RuntimeError("任务已经启动")
                if self._state.is_terminal:
                    raise RuntimeError("任务已经结束")
                if self._state is TaskStatus.PAUSED:
                    raise RuntimeError("已暂停的任务请使用继续")
                if self._ledger.remaining <= 0:
                    raise RuntimeError("没有剩余次数")
                self._store.update_status(self._task_id, TaskStatus.COUNTDOWN, None)
                self._pending_pause = None
                self._pending_stop = None
                self._wake.clear()
                self._state = TaskStatus.COUNTDOWN
                thread = threading.Thread(
                    target=self._run_new_task,
                    name=f"task-{self._task_id}",
                    daemon=True,
                )
                self._thread = thread
            self._emit_state(
                TaskStatus.COUNTDOWN,
                None,
                f"倒计时 {self._countdown_seconds:g} 秒后开始",
            )
            thread.start()

    def resume(self) -> None:
        # 继续前先等上一段线程退出，确保通道和鼠标守卫不会并发操作。
        with self._transition_lock:
            old_thread = self._thread
            if old_thread is not None and old_thread.is_alive() and old_thread is not threading.current_thread():
                old_thread.join(timeout=2.0)
                if old_thread.is_alive():
                    raise RuntimeError("上一段任务线程尚未退出")
            with self._lock:
                if self._state is not TaskStatus.PAUSED:
                    raise RuntimeError("只有已暂停的任务可以继续")
                if self._ledger.remaining <= 0:
                    raise RuntimeError("没有剩余次数")
                self._pending_pause = None
                self._pending_stop = None
                self._wake.clear()
                self._state = TaskStatus.RUNNING
                thread = threading.Thread(
                    target=self._run_resumed_task,
                    name=f"task-{self._task_id}",
                    daemon=True,
                )
                self._thread = thread
            self._emit_state(TaskStatus.RUNNING, None, "继续运行")
            thread.start()

    def pause(self, reason: str = StopReason.USER_PAUSED.value, message: str = "已暂停") -> None:
        # 暂停只在两次发送之间生效；完整的一次按下/抬起不会被拆开。
        with self._lock:
            if self._state.is_terminal or self._state is TaskStatus.PAUSED:
                return
            if self._pending_stop is not None:
                return
            self._pending_pause = (reason, message)
            self._wake.set()
            thread = self._thread
        if thread is None or not thread.is_alive():
            self._pause(reason, message)

    def stop(self, reason: str = StopReason.USER_STOPPED.value, message: str = "已停止") -> None:
        # 运行中的停止请求交给任务线程处理；暂停状态可直接结算。
        with self._lock:
            if self._state.is_terminal:
                return
            self._pending_stop = (reason, message)
            self._wake.set()
            thread = self._thread
            state = self._state
        if state is TaskStatus.PAUSED or thread is None or not thread.is_alive():
            self._stop(reason, message)

    def emergency_stop(self) -> None:
        # 全局急停与手动停止共用同一套收尾逻辑，只是原因不同。
        self.stop(StopReason.EMERGENCY_STOP.value, "全局急停")

    def join(self, timeout: float | None = None) -> bool:
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def shutdown(self, timeout: float = 3.0) -> None:
        # 退出程序时把运行中的任务保存为暂停，等待线程完成账本落盘。
        with self._lock:
            active = self._state in (TaskStatus.COUNTDOWN, TaskStatus.RUNNING)
        if active:
            self.pause(StopReason.APP_EXIT.value, "退出程序，任务已暂停")
        self.join(timeout)

    def _run_new_task(self) -> None:
        # 新任务：倒计时结束后立即发送第 1 次。
        try:
            if not self._countdown():
                return
            self._run_phase(first_delay_interval=False)
        except Exception as exc:  # noqa: BLE001 - 最后一道防线
            self._fail_internal(exc)
        finally:
            self._finish_runtime()

    def _run_resumed_task(self) -> None:
        # 继续任务：先等待一个完整间隔，不补发暂停期间欠下的次数。
        try:
            self._run_phase(first_delay_interval=True)
        except Exception as exc:  # noqa: BLE001
            self._fail_internal(exc)
        finally:
            self._finish_runtime()

    def _handle_pending_interrupts(self) -> bool:
        # 命令优先级：用户停止 > 用户暂停 > 鼠标守卫失败 > 会话状态异常。
        with self._lock:
            stop = self._pending_stop
            pause = self._pending_pause
        if stop is not None:
            self._stop(stop[0], stop[1])
            return True
        if pause is not None:
            self._pause(pause[0], pause[1])
            return True
        failure = self._channel.poll_failure()
        if failure is not None:
            # 鼠标垫通道在低级钩子里发现指针试图移出垫子。
            self._pause(failure, "鼠标试图离开点击垫")
            return True
        if self._session_check is not None:
            reason = self._session_check()
            if reason:
                self._pause(reason, "系统锁屏或会话状态变化，已自动暂停")
                return True
        return False

    def _wait_until(self, deadline: float) -> bool:
        # 可中断等待：每轮先检查中断原因，再计算剩余时间。
        while True:
            if self._handle_pending_interrupts():
                return False
            remaining = deadline - self._clock.now()
            if remaining <= 0:
                return True
            # 清除旧唤醒信号后再次检查，避免漏掉刚到达的暂停/停止请求。
            self._wake.clear()
            if self._handle_pending_interrupts():
                return False
            self._clock.wait(remaining, self._wake)

    def _countdown(self) -> bool:
        # 倒计时也使用可中断等待，用户可以在倒计时中停止或暂停。
        deadline = self._clock.now() + self._countdown_seconds
        return self._wait_until(deadline)

    def _run_phase(self, *, first_delay_interval: bool) -> None:
        # 激活通道后进入运行状态；激活失败则按原因自动暂停。
        if self._handle_pending_interrupts():
            return
        activation = self._channel.activate()
        if not activation.ok:
            self._pause(
                activation.reason or StopReason.PAD_NOT_VISIBLE.value,
                activation.error or "发送通道当前不可用",
            )
            return
        with self._lock:
            self._channel_active = True
        try:
            self._store.update_status(self._task_id, TaskStatus.RUNNING, None)
        except Exception as exc:  # noqa: BLE001
            self._fail_internal(exc)
            return
        with self._lock:
            already_running = self._state is TaskStatus.RUNNING
            self._state = TaskStatus.RUNNING
        if not already_running:
            self._emit_state(TaskStatus.RUNNING, None, "运行中")
        if self._sleep_guard is not None:
            # 只请求系统不要因空闲睡眠；不会绕过锁屏或电源策略。
            try:
                self._sleep_guard.acquire()
                with self._lock:
                    self._sleep_acquired = True
            except Exception:
                pass

        with self._lock:
            self._active_since = self._clock.now()
            self._send_times.clear()
            self._skipped_slots = 0
            self._compensated_slots = 0
        # 本阶段先按“当前剩余目标次数”安排同样数量的预约槽。
        planned_slots = self._ledger.remaining
        # 新任务立即发送；继续任务把基准时间放到一个完整间隔之后。
        base_time = self._clock.now() + (
            self._spec.interval_seconds if first_delay_interval else 0.0
        )
        completed_slots = 0
        self._emit_progress(force=True)

        # 正常排期阶段：迟到超过一个间隔的槽位先跳过，不连续补发。
        while completed_slots < planned_slots and self._ledger.remaining > 0:
            # 循环顶部与每次等待醒来后都重新检查暂停/停止/会话/守卫状态。
            if self._handle_pending_interrupts():
                return
            outcome = self._scheduler.wait_for_slot(base_time, completed_slots, self._wake)
            if outcome is WaitOutcome.INTERRUPTED:
                continue
            if outcome is WaitOutcome.SKIPPED:
                # 晚于一个间隔：跳过这个预约槽，顺延到下一槽，不连续补发。
                completed_slots += 1
                with self._lock:
                    self._skipped_slots += 1
                continue
            if outcome is WaitOutcome.SEVERE_OVERRUN:
                self._pause(StopReason.SEVERE_OVERRUN.value, "调度严重超时，已自动暂停")
                return
            if not self._send_one():
                return
            completed_slots += 1

        # 补发阶段：原计划的槽位走完后，把因跳槽而缺的目标次数按完整间隔补上。
        while self._ledger.remaining > 0:
            if not self._wait_until(self._clock.now() + self._spec.interval_seconds):
                return
            if not self._send_one(compensating=True):
                return

        self._complete()

    def _send_one(self, *, compensating: bool = False) -> bool:
        # 统一的单次发送流程：检查通道 → 发送前预留额度 → 发送 → 记录进度。
        if self._handle_pending_interrupts():
            return False
        ready = self._channel.check_ready()
        if not ready.ok:
            # 每次发送前重新检查点击垫；检查失败就暂停，不“点下去试试”。
            self._pause(
                ready.reason or StopReason.PAD_NOT_VISIBLE.value,
                ready.error or "发送前检查失败",
            )
            return False
        try:
            # 发送前必须先把本批额度落盘，异常退出时才能保守恢复。
            if not self._ledger.ensure_reserved():
                self._pause(
                    StopReason.INTERNAL_ERROR.value,
                    "无法预留发送额度，已自动暂停",
                )
                return False
        except Exception as exc:  # noqa: BLE001
            self._fail_internal(exc)
            return False
        result = self._channel.send_once()
        if not result.ok:
            # 失败的发送不计入“已发送”，按原因自动暂停并保存状态。
            self._pause(
                result.reason or StopReason.SEND_FAILED.value,
                result.error or "发送输入失败，已自动暂停",
            )
            return False
        self._ledger.record_sent()
        with self._lock:
            # 保存发送时刻，用于最近 100 次平均间隔与偏差。
            self._send_times.append(self._clock.now())
            if compensating:
                self._compensated_slots += 1
        self._ledger.checkpoint()
        self._emit_progress()
        return True

    def _freeze_elapsed(self) -> None:
        # 暂停或结束时把当前运行段的时长并入累计值，暂停时间不计入已用时。
        with self._lock:
            if self._active_since is None:
                return
            now = self._clock.now()
            self._elapsed_accumulated += max(0.0, now - self._active_since)
            self._active_since = None

    def _pause(self, reason: str, message: str) -> None:
        # 所有暂停路径统一：冻结计时、按实际发送量结算、清理运行期资源。
        with self._transition_lock:
            with self._lock:
                if self._state.is_terminal or self._state is TaskStatus.PAUSED:
                    return
            self._freeze_elapsed()
            try:
                self._ledger.settle(TaskStatus.PAUSED, reason)
            except Exception as exc:  # noqa: BLE001
                self._fail_internal(exc)
                return
            self._cleanup_runtime()
            with self._lock:
                pending_stop = self._pending_stop
            if pending_stop is not None:
                # 结算期间如果又收到了停止请求，直接升级为停止而不是暂停。
                self._stop(pending_stop[0], pending_stop[1])
                return
            with self._lock:
                self._state = TaskStatus.PAUSED
            self._emit_state(TaskStatus.PAUSED, reason, message)
            self._emit_progress(force=True)
            logger.info(
                "task=%s channel=%s total=%s interval_ms=%s sent=%s status=paused reason=%s",
                self._task_id,
                self._spec.channel.value,
                self._spec.total_count,
                self._spec.interval_ms,
                self._ledger.sent,
                reason,
            )

    def _stop(self, reason: str, message: str) -> None:
        # 停止是终态；未完成记录可用于“以剩余次数新建”，但不会自动续跑。
        with self._transition_lock:
            with self._lock:
                if self._state.is_terminal:
                    return
            self._freeze_elapsed()
            try:
                self._ledger.settle(TaskStatus.STOPPED, reason)
            except Exception as exc:  # noqa: BLE001
                self._fail_internal(exc)
                return
            self._cleanup_runtime()
            with self._lock:
                self._state = TaskStatus.STOPPED
            self._emit_state(TaskStatus.STOPPED, reason, message)
            self._emit_progress(force=True)
            logger.info(
                "task=%s channel=%s total=%s interval_ms=%s sent=%s status=stopped reason=%s",
                self._task_id,
                self._spec.channel.value,
                self._spec.total_count,
                self._spec.interval_ms,
                self._ledger.sent,
                reason,
            )

    def _complete(self) -> None:
        # 达到目标总数后立即终态结算，保证不再多发送一次。
        with self._transition_lock:
            with self._lock:
                if self._state.is_terminal:
                    return
            self._freeze_elapsed()
            try:
                self._ledger.settle(TaskStatus.COMPLETED, StopReason.COMPLETED.value)
            except Exception as exc:  # noqa: BLE001
                self._fail_internal(exc)
                return
            self._cleanup_runtime()
            with self._lock:
                self._state = TaskStatus.COMPLETED
            message = "任务完成"
            if self._compensated_slots > 0:
                message += f"（已补发 {self._compensated_slots} 次）"
            self._emit_state(TaskStatus.COMPLETED, StopReason.COMPLETED.value, message)
            self._emit_progress(force=True)
            logger.info(
                "task=%s channel=%s total=%s interval_ms=%s sent=%s compensated=%s status=completed",
                self._task_id,
                self._spec.channel.value,
                self._spec.total_count,
                self._spec.interval_ms,
                self._ledger.sent,
                self._compensated_slots,
            )

    def _fail_internal(self, exc: BaseException) -> None:
        # 兜底异常：尽力把任务落盘为失败，并确保运行期资源被清理。
        with self._transition_lock:
            with self._lock:
                if self._state.is_terminal:
                    return
            self._freeze_elapsed()
            message = f"内部错误：{exc}"
            try:
                self._ledger.settle(TaskStatus.FAILED, StopReason.INTERNAL_ERROR.value)
            except Exception:
                # 账本结算失败时至少尝试把任务标记为失败，避免下次被恢复。
                try:
                    self._store.update_status(
                        self._task_id,
                        TaskStatus.FAILED,
                        StopReason.INTERNAL_ERROR.value,
                    )
                except Exception:
                    pass
            self._cleanup_runtime()
            with self._lock:
                self._state = TaskStatus.FAILED
            self._emit_state(TaskStatus.FAILED, StopReason.INTERNAL_ERROR.value, message)
            self._emit_progress(force=True)
            logger.exception(
                "task=%s channel=%s total=%s interval_ms=%s sent=%s status=failed",
                self._task_id,
                self._spec.channel.value,
                self._spec.total_count,
                self._spec.interval_ms,
                self._ledger.sent,
                exc_info=exc,
            )

    def _cleanup_runtime(self) -> None:
        # 卸载鼠标守卫、释放防休眠请求；所有退出路径都会调用这里。
        with self._lock:
            channel_active = self._channel_active
            self._channel_active = False
            sleep_acquired = self._sleep_acquired
            self._sleep_acquired = False
        if channel_active:
            try:
                self._channel.deactivate()
            except Exception:
                pass
        if sleep_acquired and self._sleep_guard is not None:
            try:
                self._sleep_guard.release()
            except Exception:
                pass

    def _finish_runtime(self) -> None:
        # 工作线程结束前的最后清理，并清除线程引用。
        self._freeze_elapsed()
        self._cleanup_runtime()
        with self._lock:
            if self._thread is threading.current_thread():
                self._thread = None

    def _emit_progress(self, *, force: bool = False) -> None:
        # 进度信号限频：默认约每 100 毫秒最多发送一次，终态强制发送。
        if self._on_progress is None:
            return
        now = self._clock.now()
        if not force and now - self._last_progress_emit < self._progress_interval_seconds:
            return
        self._last_progress_emit = now
        with self._lock:
            sent = self._ledger.sent
            total = self._spec.total_count
            elapsed = self._elapsed_accumulated
            if self._active_since is not None:
                elapsed += max(0.0, now - self._active_since)
            send_times = list(self._send_times)
            skipped = self._skipped_slots
            compensated = self._compensated_slots
        intervals = [send_times[i] - send_times[i - 1] for i in range(1, len(send_times))]
        # 平均间隔与总体标准差只基于最近 100 个完整间隔。
        average_ms: float | None = None
        deviation_ms: float | None = None
        if intervals:
            average = sum(intervals) / len(intervals)
            variance = sum((value - average) ** 2 for value in intervals) / len(intervals)
            average_ms = average * 1000.0
            deviation_ms = math.sqrt(variance) * 1000.0
        remaining = max(0, total - sent)
        progress = TaskProgress(
            task_id=self._task_id,
            total=total,
            sent=sent,
            remaining=remaining,
            elapsed_ms=round(elapsed * 1000.0),
            estimated_remaining_ms=remaining * self._spec.interval_ms,
            average_interval_ms=average_ms,
            deviation_ms=deviation_ms,
            skipped_slots=skipped,
            compensated_slots=compensated,
        )
        try:
            self._on_progress(progress)
        except Exception:
            pass

    def _emit_state(self, status: TaskStatus, reason: str | None, message: str) -> None:
        # 状态回调可能来自工作线程或热键线程，由界面侧通过 Qt 信号排队处理。
        if self._on_state is None:
            return
        try:
            self._on_state(status, reason, message)
        except Exception:
            pass
