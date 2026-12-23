# ==================================================== #
# @Author: Fantasy_Silence                             #
# @Time: 2026-12-22                                    #
# @IDE: Visual Studio Code & PyCharm                   #
# @Python: 3.12.7                                      #
# ==================================================== #
# @Description: 任务控制器运行、暂停、停止、失败与恢复测试 #
# ==================================================== #

from __future__ import annotations

from fakes import FakeChannel, FakeClock, FakeTaskStore

from core.controller import TaskController
from domain import ChannelKind, StopReason, TaskSpec, TaskStatus


def make_task(
    store: FakeTaskStore,
    total: int = 20,
    interval_ms: int = 100,
    kind: ChannelKind = ChannelKind.HELPER_KEY,
    status: TaskStatus = TaskStatus.COUNTDOWN,
):
    # 测试统一通过假存储创建任务，便于直接断言落盘结果。
    return store.create_task(
        TaskSpec(total_count=total, interval_ms=interval_ms, channel=kind),
        status,
    )


def test_100000_sends_reach_target_and_stop() -> None:
    # 用假时钟把十万次完整跑一遍，验证到数即停且只激活/清理一次通道。
    store = FakeTaskStore()
    clock = FakeClock()
    channel = FakeChannel()
    task = make_task(store, total=100_000, interval_ms=100)
    states = []
    last_progress = []

    controller = TaskController(
        clock=clock,
        store=store,
        task=task,
        channel=channel,
        countdown_seconds=3.0,
        batch_size=1000,
        on_progress=lambda progress: (last_progress.clear(), last_progress.append(progress)),
        on_state=lambda status, reason, message: states.append((status, reason, message)),
    )
    controller.start()
    assert controller.join(20.0)

    assert channel.send_count == 100_000
    assert controller.status is TaskStatus.COMPLETED
    record = store.get_task(task.id)
    assert record.status is TaskStatus.COMPLETED
    assert record.sent_count == 100_000
    assert record.reserved_upto == 100_000
    assert states[-1][0] is TaskStatus.COMPLETED
    assert last_progress[0].task_id == task.id
    assert last_progress[0].sent == 100_000
    assert last_progress[0].remaining == 0
    assert channel.activate_calls == 1
    assert channel.deactivate_calls == 1


def test_pause_settles_actual_sends_and_resume_waits_full_interval() -> None:
    # 在第 5 次发送后暂停，检查结算、暂停不欠账和继续后等待完整间隔。
    store = FakeTaskStore()
    clock = FakeClock()
    channel = FakeChannel()
    task = make_task(store, total=20, interval_ms=100)
    times: list[float] = []
    holder: dict[str, TaskController] = {}

    def on_send(count: int) -> None:
        times.append(clock.now())
        if count == 5:
            holder["controller"].pause(StopReason.USER_PAUSED.value, "测试暂停")

    channel.on_send = on_send
    controller = TaskController(
        clock=clock,
        store=store,
        task=task,
        channel=channel,
        countdown_seconds=3.0,
        batch_size=5,
    )
    holder["controller"] = controller
    controller.start()
    assert controller.join(5.0)
    assert controller.status is TaskStatus.PAUSED
    assert channel.send_count == 5
    paused_record = store.get_task(task.id)
    assert paused_record.status is TaskStatus.PAUSED
    assert paused_record.sent_count == 5
    assert paused_record.reserved_upto == 5
    pause_time = clock.now()
    assert times[-1] == pause_time

    controller.resume()
    assert controller.join(5.0)
    assert controller.status is TaskStatus.COMPLETED
    assert channel.send_count == 20
    assert len(times) == 20
    assert times[5] - pause_time >= 0.1 - 1e-9
    final_record = store.get_task(task.id)
    assert final_record.status is TaskStatus.COMPLETED
    assert final_record.sent_count == 20
    assert channel.activate_calls == 2
    assert channel.deactivate_calls == 2


def test_stop_ends_task_without_extra_sends() -> None:
    # 停止是终态，停止后不应再发送任何一次。
    store = FakeTaskStore()
    clock = FakeClock()
    channel = FakeChannel()
    task = make_task(store, total=20, interval_ms=100)
    holder: dict[str, TaskController] = {}

    def on_send(count: int) -> None:
        if count == 3:
            holder["controller"].stop(StopReason.USER_STOPPED.value, "测试停止")

    channel.on_send = on_send
    controller = TaskController(
        clock=clock,
        store=store,
        task=task,
        channel=channel,
        countdown_seconds=3.0,
        batch_size=10,
    )
    holder["controller"] = controller
    controller.start()
    assert controller.join(5.0)
    assert controller.status is TaskStatus.STOPPED
    assert channel.send_count == 3
    record = store.get_task(task.id)
    assert record.status is TaskStatus.STOPPED
    assert record.sent_count == 3
    assert record.stop_reason == StopReason.USER_STOPPED.value


def test_send_failure_pauses_and_does_not_count_failed_send() -> None:
    # 失败的发送不计入已发送，任务自动暂停并保存原因。
    store = FakeTaskStore()
    clock = FakeClock()
    channel = FakeChannel(fail_attempts={5})
    task = make_task(store, total=20, interval_ms=100)
    states = []
    controller = TaskController(
        clock=clock,
        store=store,
        task=task,
        channel=channel,
        countdown_seconds=3.0,
        on_state=lambda status, reason, message: states.append((status, reason, message)),
    )
    controller.start()
    assert controller.join(5.0)
    assert controller.status is TaskStatus.PAUSED
    assert channel.send_count == 4
    assert channel.attempts == 5
    assert states[-1][0] is TaskStatus.PAUSED
    assert states[-1][1] == StopReason.SEND_FAILED.value
    record = store.get_task(task.id)
    assert record.status is TaskStatus.PAUSED
    assert record.sent_count == 4
    assert record.reserved_upto == 4


def test_channel_activation_failure_pauses_at_zero() -> None:
    # 通道激活失败时一条也不发，保留为可继续的暂停状态。
    store = FakeTaskStore()
    clock = FakeClock()
    channel = FakeChannel(fail_activate=True)
    task = make_task(store, total=10, interval_ms=100)
    controller = TaskController(
        clock=clock,
        store=store,
        task=task,
        channel=channel,
        countdown_seconds=3.0,
    )
    controller.start()
    assert controller.join(5.0)
    assert controller.status is TaskStatus.PAUSED
    assert channel.send_count == 0
    record = store.get_task(task.id)
    assert record.status is TaskStatus.PAUSED
    assert record.sent_count == 0
    assert record.stop_reason == StopReason.PAD_NOT_VISIBLE.value


def test_recovered_task_does_not_auto_run_and_never_overshoots() -> None:
    # 恢复的暂停任务不会自动运行，继续后只补发剩余额度，不会超过原定总数。
    store = FakeTaskStore()
    clock = FakeClock()
    channel = FakeChannel()
    task = make_task(store, total=50, interval_ms=100, status=TaskStatus.RUNNING)
    store.reserve(task.id, 10)
    recovered = store.recover_interrupted()
    assert len(recovered) == 1
    record = recovered[0]
    assert record.status is TaskStatus.PAUSED
    assert record.sent_count == 10
    assert record.conservative_deduction == 10

    controller = TaskController(
        clock=clock,
        store=store,
        task=record,
        channel=channel,
        countdown_seconds=3.0,
        batch_size=20,
    )
    assert controller.status is TaskStatus.PAUSED
    assert channel.send_count == 0
    controller.resume()
    assert controller.join(5.0)
    assert controller.status is TaskStatus.COMPLETED
    # 保守扣除的 10 次不再补发，剩余 40 次发送后到达原定总数 50。
    assert channel.send_count == 40
    final_record = store.get_task(task.id)
    assert final_record.status is TaskStatus.COMPLETED
    assert final_record.sent_count == 50
    assert final_record.conservative_deduction == 10


def test_late_slot_is_skipped_without_catch_up_burst() -> None:
    # 在发送过程中推进时钟，制造多个迟到槽，确认任务末尾按间隔补发到目标总数。
    store = FakeTaskStore()
    clock = FakeClock()
    channel = FakeChannel()
    task = make_task(store, total=10, interval_ms=100)
    last_progress = []

    def on_send(count: int) -> None:
        if count == 3:
            clock.advance(0.55)

    channel.on_send = on_send
    controller = TaskController(
        clock=clock,
        store=store,
        task=task,
        channel=channel,
        countdown_seconds=3.0,
        on_progress=lambda progress: (last_progress.clear(), last_progress.append(progress)),
    )
    controller.start()
    assert controller.join(5.0)
    assert controller.status is TaskStatus.COMPLETED
    assert channel.send_count == 10
    assert last_progress[0].skipped_slots >= 2
    assert last_progress[0].compensated_slots == last_progress[0].skipped_slots
