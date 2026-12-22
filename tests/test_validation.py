# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 任务参数边界、频率换算与显示格式测试 #
# =============================================== #

from __future__ import annotations

from datetime import datetime

import pytest

from domain import (
    MAX_INTERVAL_MS,
    MAX_TOTAL_COUNT,
    MIN_INTERVAL_MS,
    MIN_TOTAL_COUNT,
    ChannelKind,
    StopReason,
    TaskSpec,
    frequency_from_interval_ms,
    interval_ms_from_frequency,
    validate_interval_ms,
    validate_total_count,
)
from ui.formatting import (
    describe_reason,
    format_duration_ms,
    format_finish_time,
    format_frequency_hz,
    format_interval_ms,
)


def test_valid_total_count_bounds() -> None:
    # 合法边界值应被接受。
    assert validate_total_count(MIN_TOTAL_COUNT) == 1
    assert validate_total_count(MAX_TOTAL_COUNT) == 9_999_999


@pytest.mark.parametrize("value", [0, -1, 10_000_000, 1.5, True, "100"])
def test_invalid_total_count(value: object) -> None:
    # 0、负数、超大数、小数、布尔值和字符串都必须被拒绝。
    with pytest.raises(ValueError, match="总次数"):
        validate_total_count(value)


def test_interval_bounds() -> None:
    # 间隔的最小值和最大值都必须精确对应毫秒边界。
    assert validate_interval_ms(MIN_INTERVAL_MS) == 10
    assert validate_interval_ms(MAX_INTERVAL_MS) == 86_400_000
    for value in (9, 86_400_001, 1.5, True):
        with pytest.raises(ValueError, match="间隔"):
            validate_interval_ms(value)


def test_spec_allows_large_task() -> None:
    # 十万次、0.1 秒是方案中的典型长任务，不应再被旧上限拦截。
    spec = TaskSpec(total_count=100_000, interval_ms=100, channel=ChannelKind.HELPER_KEY)
    assert spec.expected_duration_ms == 10_000_000
    assert spec.frequency_hz == pytest.approx(10.0)
    assert spec.needs_long_task_confirmation is True


def test_spec_short_task_does_not_need_confirmation() -> None:
    spec = TaskSpec(total_count=10, interval_ms=50, channel=ChannelKind.MOUSE_PAD)
    assert spec.needs_long_task_confirmation is False


def test_frequency_conversion() -> None:
    # 间隔与频率双向换算，并检查越界换算会报错。
    assert frequency_from_interval_ms(100) == pytest.approx(10.0)
    assert frequency_from_interval_ms(10) == pytest.approx(100.0)
    assert interval_ms_from_frequency(100.0) == 10
    assert interval_ms_from_frequency(5.0) == 200
    assert frequency_from_interval_ms(200) == pytest.approx(5.0)
    with pytest.raises(ValueError, match="间隔"):
        interval_ms_from_frequency(1000.0)
    with pytest.raises(ValueError, match="频率"):
        interval_ms_from_frequency(0.0)


def test_preview_formatting() -> None:
    # 验证界面展示文本，包含超出 datetime 范围时的兜底文案。
    assert format_duration_ms(10_000_000) == "2 小时 46 分 40 秒"
    assert format_frequency_hz(10.0) == "10 次/秒"
    assert format_interval_ms(200) == "0.2 秒"
    assert format_finish_time(datetime.now(), MAX_TOTAL_COUNT * MAX_INTERVAL_MS) == "超出可显示范围"
    assert describe_reason(StopReason.COMPLETED.value) == "任务完成"
    assert describe_reason("some_unknown_reason") == "some_unknown_reason"
