# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 领域模型：任务参数、状态、进度与基础校验 #
# =============================================== #

"""领域模型与基础校验：不依赖 Qt，也不调用任何 Win32 API。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

APP_NAME = "WuwaTappo 受控连点器"
APP_VERSION = "0.1.2"

# 任务参数的硬性边界：总次数是正整数，间隔以整数毫秒保存。
MIN_TOTAL_COUNT = 1
MAX_TOTAL_COUNT = 9_999_999
MIN_INTERVAL_MS = 10
MAX_INTERVAL_MS = 86_400_000
DEFAULT_TOTAL_COUNT = 1000
DEFAULT_INTERVAL_MS = 100

# 默认辅助键、倒计时时长，以及触发长任务二次确认的阈值。
DEFAULT_HELPER_KEY = "F24"
COUNTDOWN_SECONDS = 3.0
LONG_TASK_MIN_COUNT = 100_000
LONG_TASK_MIN_DURATION_MS = 30 * 60 * 1000


class LedgerInvariantError(RuntimeError):
    """账本额度与结算规则被破坏。"""


class ChannelKind(StrEnum):
    # 两条通道互不替代，各自需要独立校准。
    MOUSE_PAD = "mouse_pad"
    HELPER_KEY = "helper_key"


class TaskStatus(StrEnum):
    # idle 只存在于界面和内存中；其余状态会写入任务账本。
    IDLE = "idle"
    COUNTDOWN = "countdown"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    STOPPED = "stopped"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        # 终态任务不再允许继续或再次结算。
        return self in (TaskStatus.COMPLETED, TaskStatus.STOPPED, TaskStatus.FAILED)

    @property
    def is_active(self) -> bool:
        # 活跃状态包括倒计时、运行和等待用户继续的暂停。
        return self in (TaskStatus.COUNTDOWN, TaskStatus.RUNNING, TaskStatus.PAUSED)


class StopReason(StrEnum):
    # 停止/暂停原因持久化后由界面翻译成中文显示。
    COMPLETED = "completed"
    USER_PAUSED = "user_paused"
    USER_STOPPED = "user_stopped"
    EMERGENCY_STOP = "emergency_stop"
    PAD_NOT_VISIBLE = "pad_not_visible"
    CURSOR_OUTSIDE_PAD = "cursor_outside_pad"
    PAD_COVERED = "pad_covered"
    WINDOW_MINIMIZED = "window_minimized"
    MOUSE_ESCAPED_PAD = "mouse_escaped_pad"
    GUARD_FAILED = "guard_failed"
    SESSION_LOCKED = "session_locked"
    SESSION_DISCONNECTED = "session_disconnected"
    DISPLAY_CHANGED = "display_changed"
    SEND_FAILED = "send_failed"
    SEVERE_OVERRUN = "severe_overrun"
    HELPER_KEY_UNSUPPORTED = "helper_key_unsupported"
    RESTORED = "restored"
    APP_EXIT = "app_exit"
    INTERNAL_ERROR = "internal_error"
    CALIBRATION_REQUIRED = "calibration_required"
    RESTART_REQUIRED = "restart_required"


def validate_total_count(value: object) -> int:
    # 显式排除 bool，因为 Python 中 True 也是 int。
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("总次数必须是正整数")
    if not MIN_TOTAL_COUNT <= value <= MAX_TOTAL_COUNT:
        raise ValueError(f"总次数必须在 {MIN_TOTAL_COUNT:,}～{MAX_TOTAL_COUNT:,} 之间")
    return value


def validate_interval_ms(value: object) -> int:
    # 间隔只接受整数毫秒，避免浮点误差进入排期计算。
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("间隔必须是整数毫秒")
    if not MIN_INTERVAL_MS <= value <= MAX_INTERVAL_MS:
        raise ValueError(
            f"间隔必须在 {MIN_INTERVAL_MS}～{MAX_INTERVAL_MS:,} 毫秒"
            f"（{MIN_INTERVAL_MS / 1000:g}～{MAX_INTERVAL_MS / 1000:g} 秒）之间"
        )
    return value


def frequency_from_interval_ms(interval_ms: int) -> float:
    # 界面上的“等效频率”由间隔换算而来，只用于显示和双向输入。
    validate_interval_ms(interval_ms)
    return 1000.0 / interval_ms


def interval_ms_from_frequency(hz: float) -> int:
    # 频率换算回毫秒后仍要经过同一套范围校验。
    if not math.isfinite(hz) or hz <= 0:
        raise ValueError("频率必须是大于 0 的有限数")
    return validate_interval_ms(round(1000.0 / hz))


def calibration_key(channel: ChannelKind, helper_key: str = DEFAULT_HELPER_KEY) -> str:
    # 校准记录按“通道 + 辅助键”保存；鼠标垫通道只有一个固定 key。
    if channel is ChannelKind.HELPER_KEY:
        return f"helper_key:{helper_key.strip().upper()}"
    return "mouse_pad"


@dataclass(frozen=True)
class TaskSpec:
    """不可变的任务参数，构造时立即完成范围校验。"""

    total_count: int
    interval_ms: int
    channel: ChannelKind
    helper_key: str = DEFAULT_HELPER_KEY

    def __post_init__(self) -> None:
        # frozen dataclass 通过 object.__setattr__ 规范化辅助键大小写。
        validate_total_count(self.total_count)
        validate_interval_ms(self.interval_ms)
        if not isinstance(self.channel, ChannelKind):
            raise ValueError("发送通道无效")
        if self.channel is ChannelKind.HELPER_KEY and not self.helper_key.strip():
            raise ValueError("辅助键不能为空")
        object.__setattr__(self, "helper_key", self.helper_key.strip().upper())

    @property
    def interval_seconds(self) -> float:
        return self.interval_ms / 1000.0

    @property
    def frequency_hz(self) -> float:
        return frequency_from_interval_ms(self.interval_ms)

    @property
    def expected_duration_ms(self) -> int:
        # 预计耗时按“总次数 × 间隔”估算，与实际发送完成时刻无关。
        return self.total_count * self.interval_ms

    @property
    def needs_long_task_confirmation(self) -> bool:
        # 十万次或预计半小时以上时，开始前需要向用户二次确认。
        return (
            self.total_count >= LONG_TASK_MIN_COUNT
            or self.expected_duration_ms >= LONG_TASK_MIN_DURATION_MS
        )


@dataclass(frozen=True)
class TaskRecord:
    """持久化后的任务快照；预留上限与保守扣除用于异常恢复。"""

    id: int
    spec: TaskSpec
    status: TaskStatus
    sent_count: int = 0
    reserved_upto: int = 0
    conservative_deduction: int = 0
    created_at: str = ""
    updated_at: str = ""
    finished_at: str | None = None
    stop_reason: str | None = None

    @property
    def remaining(self) -> int:
        # 剩余次数为计划总数减去已确认发送数，不会被算成负数。
        return max(0, self.spec.total_count - self.sent_count)


@dataclass(frozen=True)
class TaskProgress:
    """发送给界面的进度快照，不携带任何用户输入内容。"""

    task_id: int
    total: int
    sent: int
    remaining: int
    elapsed_ms: int
    estimated_remaining_ms: int
    average_interval_ms: float | None = None
    deviation_ms: float | None = None
    skipped_slots: int = 0
    compensated_slots: int = 0
