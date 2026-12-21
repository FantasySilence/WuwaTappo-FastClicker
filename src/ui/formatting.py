# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 时长、次数、频率与停止原因显示格式   #
# =============================================== #

from __future__ import annotations

from datetime import datetime, timedelta

from domain import ChannelKind, StopReason


def format_count(value: int) -> str:
    # 界面统一使用千位分隔符展示次数，避免长数字看错位数。
    return f"{value:,}"


def format_duration_ms(ms: int | float) -> str:
    # 短时长保留一位小数，长时长按小时/分/秒拆分，便于阅读。
    seconds = max(0.0, float(ms) / 1000.0)
    if seconds < 10:
        return f"{seconds:.1f} 秒"
    if seconds < 60:
        return f"{seconds:.0f} 秒"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours} 小时")
    if minutes:
        parts.append(f"{minutes} 分")
    if secs or not parts:
        parts.append(f"{secs} 秒")
    return " ".join(parts)


def _trim_number(value: float, decimals: int) -> str:
    # 去掉小数点后多余的 0，让 10.000 显示为 10。
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def format_frequency_hz(hz: float) -> str:
    # 极低频率需要更多小数位，否则会被四舍五入成 0。
    decimals = 6 if hz < 0.01 else 3
    return f"{_trim_number(hz, decimals)} 次/秒"


def format_interval_ms(interval_ms: int) -> str:
    return f"{_trim_number(interval_ms / 1000.0, 3)} 秒"


def format_interval_average(
    average_ms: float | None,
    deviation_ms: float | None,
) -> str:
    # 没有测量值时使用破折号，避免冒充 0 毫秒。
    if average_ms is None:
        return "—"
    if deviation_ms is None:
        return f"平均 {average_ms:.1f} ms"
    return f"平均 {average_ms:.1f} ms（±{deviation_ms:.1f} ms）"


def format_finish_time(start: datetime, duration_ms: int) -> str:
    # 目标次数与最大间隔的组合可能超过 datetime 可表示范围，这里兜底显示。
    try:
        finish = start + timedelta(milliseconds=duration_ms)
    except OverflowError:
        return "超出可显示范围"
    return finish.strftime("%Y-%m-%d %H:%M:%S")


def channel_display_name(channel: ChannelKind, helper_key: str) -> str:
    # 界面和长任务确认框中使用的通道名称。
    if channel is ChannelKind.MOUSE_PAD:
        return "鼠标垫"
    return f"辅助键（{helper_key}）"


def describe_reason(reason: str | None) -> str:
    # 把持久化的停止原因代码翻译为面向用户的中文说明。
    if not reason:
        return ""
    mapping = {
        StopReason.COMPLETED.value: "任务完成",
        StopReason.USER_PAUSED.value: "用户暂停",
        StopReason.USER_STOPPED.value: "用户停止",
        StopReason.EMERGENCY_STOP.value: "全局急停",
        StopReason.PAD_NOT_VISIBLE.value: "点击垫不可见",
        StopReason.CURSOR_OUTSIDE_PAD.value: "光标不在点击垫内",
        StopReason.PAD_COVERED.value: "点击垫被其他窗口遮挡",
        StopReason.WINDOW_MINIMIZED.value: "窗口已最小化",
        StopReason.MOUSE_ESCAPED_PAD.value: "鼠标试图离开点击垫",
        StopReason.GUARD_FAILED.value: "鼠标位置守卫安装失败",
        StopReason.SESSION_LOCKED.value: "系统已锁屏或切换到安全桌面",
        StopReason.SESSION_DISCONNECTED.value: "系统会话已断开",
        StopReason.DISPLAY_CHANGED.value: "显示设置已变化",
        StopReason.SEND_FAILED.value: "发送输入失败",
        StopReason.SEVERE_OVERRUN.value: "调度严重超时",
        StopReason.HELPER_KEY_UNSUPPORTED.value: "辅助键不可用",
        StopReason.RESTORED.value: "上次未完成的任务已恢复为暂停状态",
        StopReason.APP_EXIT.value: "退出程序",
        StopReason.INTERNAL_ERROR.value: "内部错误",
        StopReason.CALIBRATION_REQUIRED.value: "当前通道尚未校准",
        StopReason.RESTART_REQUIRED.value: "需要重新开始任务",
    }
    return mapping.get(reason, reason)
