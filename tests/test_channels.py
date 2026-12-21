# ================================================ #
# @Author: Fantasy_Silence                         #
# @Time: 2026-12-22                                #
# @IDE: Visual Studio Code & PyCharm               #
# @Python: 3.12.7                                  #
# ================================================ #
# @Description: 鼠标垫、辅助键、鼠标守卫与校准流程测试 #
# ================================================ #

from __future__ import annotations

import ctypes
import sys
import threading
from dataclasses import replace

import pytest
from fakes import FakeChannel, FakeInputBackend

from channels.calibration import calibrate_channel
from channels.helper_key import HelperKeyChannel
from channels.mouse_pad import MousePadChannel
from domain import StopReason
from platform_win.window_probe import PadState


class FakePadProbe:
    # 可控的点击垫状态探针，测试中直接替换 state 触发各种失败场景。
    def __init__(self, state: PadState) -> None:
        self.state = state
        self.inspections = 0

    def inspect(self) -> PadState:
        self.inspections += 1
        return self.state


class FakeGuard:
    # 记录守卫的安装、矩形更新和停止次数，并允许手动触发逃逸回调。
    def __init__(self, on_escape) -> None:
        self.on_escape = on_escape
        self.started_rect: tuple[int, int, int, int] | None = None
        self.rect: tuple[int, int, int, int] | None = None
        self.stops = 0
        self.start_ok = True

    def start(self, rect: tuple[int, int, int, int]) -> bool:
        self.started_rect = rect
        self.rect = rect
        return self.start_ok

    def update_rect(self, rect: tuple[int, int, int, int] | None) -> None:
        self.rect = rect

    def stop(self) -> None:
        self.stops += 1


def ready_state(**overrides) -> PadState:
    # 点击垫就绪时的默认事实，可用 overrides 构造异常状态。
    state = PadState(
        hwnd=4242,
        visible=True,
        minimized=False,
        rect=(0, 0, 100, 100),
        cursor=(50, 50),
        window_at_cursor=4242,
    )
    return replace(state, **overrides)


def make_mouse_channel(state: PadState, *, guard: FakeGuard | None = None):
    # 组装鼠标垫通道及假后端、假探针和守卫列表，方便断言副作用。
    probe = FakePadProbe(state)
    backend = FakeInputBackend()
    guards: list[FakeGuard] = []

    def factory(on_escape) -> FakeGuard:
        created = guard if guard is not None else FakeGuard(on_escape)
        guards.append(created)
        return created

    channel = MousePadChannel(probe, backend, factory)
    return channel, backend, probe, guards


def test_mouse_pad_requires_ready_state_and_sends_only_to_pad() -> None:
    # 正常路径：激活时安装守卫，点击发生在垫内，卸载时只清理一次。
    channel, backend, _probe, guards = make_mouse_channel(ready_state())
    wake = threading.Event()
    channel.bind_wakeup(wake.set)
    assert channel.activate().ok
    assert guards[0].started_rect == (0, 0, 100, 100)
    assert channel.send_once().ok
    assert backend.clicks == 1
    channel.deactivate()
    assert guards[0].stops == 1
    assert backend.clicks == 1


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (ready_state(visible=False), StopReason.PAD_NOT_VISIBLE.value),
        (ready_state(minimized=True), StopReason.WINDOW_MINIMIZED.value),
        (ready_state(rect=None), StopReason.PAD_NOT_VISIBLE.value),
        (ready_state(cursor=None), StopReason.CURSOR_OUTSIDE_PAD.value),
        (ready_state(cursor=(150, 150)), StopReason.CURSOR_OUTSIDE_PAD.value),
        (ready_state(window_at_cursor=999), StopReason.PAD_COVERED.value),
    ],
)
def test_mouse_pad_check_failures_stop_before_click(state: PadState, reason: str) -> None:
    # 不可见、最小化、光标不在垫内或被遮挡时，检查失败且不能触发点击。
    channel, backend, _probe, _guards = make_mouse_channel(state)
    result = channel.check_ready()
    assert not result.ok
    assert result.reason == reason
    assert not channel.send_once().ok
    assert backend.clicks == 0


def test_mouse_guard_escape_notifies_wake_and_deactivate_cleans_up() -> None:
    # 守卫报告逃逸后唤醒控制器并留下原因，deactivate 会清理原因。
    channel, backend, _probe, guards = make_mouse_channel(ready_state())
    wake = threading.Event()
    channel.bind_wakeup(wake.set)
    assert channel.activate().ok
    guard = guards[0]
    guard.on_escape()
    assert wake.is_set()
    assert channel.poll_failure() == StopReason.MOUSE_ESCAPED_PAD.value
    assert backend.clicks == 0
    channel.deactivate()
    assert guard.stops == 1
    assert channel.poll_failure() is None


def test_mouse_guard_tracks_updated_pad_rect() -> None:
    # 窗口移动或缩放后，通道应把新的点击垫矩形同步给守卫。
    channel, _backend, probe, guards = make_mouse_channel(ready_state())
    assert channel.activate().ok
    probe.state = ready_state(rect=(10, 10, 200, 200), cursor=(50, 50), window_at_cursor=4242)
    assert channel.check_ready().ok
    assert guards[0].rect == (10, 10, 200, 200)


def test_mouse_guard_installation_failure_blocks_activation() -> None:
    # 守卫安装失败时通道不可进入运行状态。
    guard = FakeGuard(lambda: None)
    guard.start_ok = False
    channel, _backend, _probe, _guards = make_mouse_channel(ready_state(), guard=guard)
    result = channel.activate()
    assert not result.ok
    assert result.reason == StopReason.GUARD_FAILED.value


def test_helper_key_sends_configured_virtual_key() -> None:
    # F24 的虚拟键码是 0x87，发送一次只调用一次后端。
    backend = FakeInputBackend()
    channel = HelperKeyChannel("f24", backend)
    assert channel.vk == 0x87
    assert channel.send_once().ok
    assert backend.keys == [0x87]


def test_helper_key_unknown_key_is_rejected() -> None:
    # 不支持的辅助键应在检查阶段被拒绝，不调用输入后端。
    backend = FakeInputBackend()
    channel = HelperKeyChannel("NotAKey", backend)
    result = channel.check_ready()
    assert not result.ok
    assert result.reason == StopReason.HELPER_KEY_UNSUPPORTED.value
    assert not channel.send_once().ok
    assert backend.keys == []


def test_helper_key_backend_failure_is_reported() -> None:
    # 后端拒绝按键时，通道应透传 SEND_FAILED 原因。
    backend = FakeInputBackend()
    backend.fail_keys = True
    channel = HelperKeyChannel("F24", backend)
    result = channel.send_once()
    assert not result.ok
    assert result.reason == StopReason.SEND_FAILED.value
    assert backend.keys == [0x87]


def test_calibration_sends_ten_samples_then_waits_two_seconds() -> None:
    # 校准固定发送 10 次，间隔 0.1 秒，最后等待 2 秒。
    backend = FakeInputBackend()
    channel = HelperKeyChannel("F24", backend)
    sleeps: list[float] = []
    outcome = calibrate_channel(channel, sleeps.append)
    assert outcome.ok
    assert outcome.sent == 10
    assert backend.keys == [0x87] * 10
    assert sleeps == [0.1] * 9 + [2.0]


def test_calibration_failure_does_not_claim_success() -> None:
    # 中途发送失败时返回不通过，并且不进行成功后的等待。
    channel = FakeChannel(fail_attempts={3})
    sleeps: list[float] = []
    outcome = calibrate_channel(channel, sleeps.append)
    assert not outcome.ok
    assert outcome.sent == 2
    assert sleeps == [0.1, 0.1]


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 结构体仅在 Windows 上检查")
def test_win32_input_struct_layout_has_expected_size() -> None:
    # 64 位 Windows 下 INPUT 结构体必须为 40 字节，否则 SendInput 会静默失效。
    from platform_win import input_send

    assert ctypes.sizeof(input_send.INPUT) == 40


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 结构体仅在 Windows 上检查")
def test_partial_send_rescue_releases_accepted_press_events() -> None:
    # 部分事件被接受时，应生成对应的抬起事件，避免按键或鼠标卡住。
    from platform_win import input_send

    mouse_events = (
        input_send._mouse_input(input_send.MOUSEEVENTF_LEFTDOWN),
        input_send._mouse_input(input_send.MOUSEEVENTF_LEFTUP),
    )
    releases = input_send._rescue_inputs(mouse_events, 1)
    assert [item.mi.dwFlags for item in releases] == [input_send.MOUSEEVENTF_LEFTUP]

    key_events = (
        input_send._keyboard_input(0x87, 0),
        input_send._keyboard_input(0x87, input_send.KEYEVENTF_KEYUP),
    )
    releases = input_send._rescue_inputs(key_events, 1)
    assert len(releases) == 1
    assert releases[0].ki.wVk == 0x87
    assert releases[0].ki.dwFlags == input_send.KEYEVENTF_KEYUP
