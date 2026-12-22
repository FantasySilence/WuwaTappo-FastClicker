# ====================================================== #
# @Author: Fantasy_Silence                               #
# @Time: 2026-12-22                                      #
# @IDE: Visual Studio Code & PyCharm                     #
# @Python: 3.12.7                                        #
# ====================================================== #
# @Description: 主窗口表单、校准门槛、暂停恢复与启动集成测试 #
# ====================================================== #

from __future__ import annotations

from pathlib import Path

import pytest
from fakes import FakeChannel, FakeClock, FakeHotkey, FakeSleepGuard, FakeTaskStore
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon

from domain import APP_VERSION, ChannelKind, TaskSpec, TaskStatus
from storage.settings_store import SettingsStore
from ui.main_window import MainWindow


def make_window(
    tmp_path: Path,
    qtbot,
    *,
    store: FakeTaskStore | None = None,
    settings: SettingsStore | None = None,
    channel: FakeChannel | None = None,
):
    # 用假依赖构造真实主窗口；关闭托盘，避免离屏测试依赖系统托盘。
    store = store or FakeTaskStore()
    settings = settings or SettingsStore(tmp_path / "settings.json")
    channel = channel or FakeChannel(ChannelKind.MOUSE_PAD)

    def provider_builder(_hwnd_provider):
        def get_channel(channel_kind: ChannelKind, helper_key: str):
            return channel

        return get_channel

    window = MainWindow(
        store=store,
        settings=settings,
        clock=FakeClock(),
        hotkey=FakeHotkey(),
        channel_provider_builder=provider_builder,
        session_probe=lambda: None,
        sleep_guard_factory=FakeSleepGuard,
        app_version=APP_VERSION,
        icon=QIcon(),
        enable_tray=False,
    )
    qtbot.addWidget(window)
    return window, store, settings, channel


def test_large_task_preview_and_frequency_conversion(tmp_path: Path, qtbot) -> None:
    # 十万次、0.1 秒应显示为约 2 小时 46 分 40 秒，并按 5 次/秒换算成 0.2 秒。
    window, _store, _settings, _channel = make_window(tmp_path, qtbot)
    window.form.total_spin.setValue(100_000)
    window.form.interval_spin.setValue(0.1)
    assert window.form.preview_label.text() == "约 2 小时 46 分 40 秒"
    assert window.form.frequency_spin.text() == "10 次/秒"
    assert window.progress_bar.maximum() == 100_000
    assert window.total_value.text() == "100,000"

    window.form.frequency_spin.setValue(5.0)
    assert window.form.interval_spin.value() == pytest.approx(0.2)
    assert window.form.preview_label.text() == "约 5 小时 33 分 20 秒"
    assert window.form.frequency_spin.text() == "5 次/秒"


def test_form_spinboxes_enforce_boundaries(tmp_path: Path, qtbot) -> None:
    # 界面输入框本身也限制在合法范围内，防止生成非法 TaskSpec。
    window, _store, _settings, _channel = make_window(tmp_path, qtbot)
    window.form.total_spin.setValue(0)
    assert window.form.total_spin.value() == 1
    window.form.total_spin.setValue(10_000_000)
    assert window.form.total_spin.value() == 9_999_999
    window.form.interval_spin.setValue(0.001)
    assert window.form.interval_spin.value() == pytest.approx(0.01)
    assert window.form.frequency_spin.value() == pytest.approx(100.0)
    window.form.interval_spin.setValue(100_000.0)
    assert window.form.interval_spin.value() == pytest.approx(86400.0)


def test_start_requires_calibration_and_channel_switch_updates_state(
    tmp_path: Path,
    qtbot,
) -> None:
    # 通道未校准不能开始；切换通道会重新检查该通道的校准状态。
    window, _store, settings, _channel = make_window(tmp_path, qtbot)
    assert not window.start_button.isEnabled()

    settings.set_calibration("mouse_pad", passed=True, app_version=APP_VERSION)
    window._refresh_controls()
    assert window.start_button.isEnabled()

    helper_index = window.form.channel_combo.findData(ChannelKind.HELPER_KEY.value)
    window.form.channel_combo.setCurrentIndex(helper_index)
    assert not window.start_button.isEnabled()

    settings.set_calibration("helper_key:F24", passed=True, app_version=APP_VERSION)
    window._refresh_controls()
    assert window.start_button.isEnabled()


def test_restored_paused_task_is_read_only_and_not_auto_started(
    tmp_path: Path,
    qtbot,
) -> None:
    # 恢复任务只显示为暂停，表单只读，不会自动发送，最多只能手动继续。
    store = FakeTaskStore()
    settings = SettingsStore(tmp_path / "settings.json")
    settings.set_calibration("mouse_pad", passed=True, app_version=APP_VERSION)
    store.create_task(
        TaskSpec(total_count=50, interval_ms=100, channel=ChannelKind.MOUSE_PAD),
        TaskStatus.PAUSED,
    )
    window, _store, _settings, channel = make_window(
        tmp_path,
        qtbot,
        store=store,
        settings=settings,
        channel=FakeChannel(ChannelKind.MOUSE_PAD),
    )
    assert window._controller is not None
    assert window._controller.status is TaskStatus.PAUSED
    assert not window.form.total_spin.isEnabled()
    assert not window.start_button.isEnabled()
    assert window.continue_button.isEnabled()
    assert window.stop_button.isEnabled()
    assert "已暂停" in window.status_label.text()
    assert channel.send_count == 0


def test_start_button_runs_through_controller_to_completion(
    tmp_path: Path,
    qtbot,
) -> None:
    # 点击开始后通过假控制器完整跑完 5 次，验证信号回传和按钮状态收敛。
    store = FakeTaskStore()
    settings = SettingsStore(tmp_path / "settings.json")
    settings.set_calibration("mouse_pad", passed=True, app_version=APP_VERSION)
    channel = FakeChannel(ChannelKind.MOUSE_PAD)
    window, _store, _settings, _channel = make_window(
        tmp_path,
        qtbot,
        store=store,
        settings=settings,
        channel=channel,
    )
    window.form.total_spin.setValue(5)
    window.form.interval_spin.setValue(0.1)
    assert window.start_button.isEnabled()

    qtbot.mouseClick(window.start_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: channel.send_count == 5 and window._controller is None,
        timeout=5000,
    )
    assert "任务完成" in window.status_label.text()
    assert channel.send_count == 5
    assert not window._hotkey.active
    assert window.start_button.isEnabled()


def test_form_preferences_persist_across_restart(tmp_path: Path, qtbot) -> None:
    # 修改表单选择后关闭窗口，重新打开应恢复次数、间隔、通道和辅助键。
    settings = SettingsStore(tmp_path / "settings.json")
    first, _store, _settings, _channel = make_window(
        tmp_path,
        qtbot,
        settings=settings,
    )
    first.form.total_spin.setValue(12_345)
    first.form.interval_spin.setValue(0.02)
    helper_index = first.form.channel_combo.findData(ChannelKind.HELPER_KEY.value)
    first.form.channel_combo.setCurrentIndex(helper_index)
    first.form.helper_key_combo.setCurrentText("F23")
    first.shutdown()

    second, _store2, _settings2, _channel2 = make_window(
        tmp_path,
        qtbot,
        settings=settings,
    )
    spec = second.form.spec()
    assert spec.total_count == 12_345
    assert spec.interval_ms == 20
    assert spec.channel is ChannelKind.HELPER_KEY
    assert spec.helper_key == "F23"
