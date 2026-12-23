# ==================================================== #
# @Author: Fantasy_Silence                             #
# @Time: 2026-12-22                                    #
# @IDE: Visual Studio Code & PyCharm                   #
# @Python: 3.12.7                                      #
# ==================================================== #
# @Description: 主窗口：任务卡、校准、进度、控制与托盘联动 #
# ==================================================== #

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from channels.base import Channel
from channels.calibration import (
    CALIBRATION_COUNT,
    CalibrationSendOutcome,
    calibrate_channel,
)
from core.clock import Clock
from core.controller import SleepGuardLike, TaskController
from domain import (
    APP_NAME,
    APP_VERSION,
    COUNTDOWN_SECONDS,
    ChannelKind,
    StopReason,
    TaskProgress,
    TaskRecord,
    TaskSpec,
    TaskStatus,
    calibration_key,
)
from storage.settings_store import SettingsStore
from storage.task_store import TaskStore
from ui.click_pad import ClickPad
from ui.formatting import (
    channel_display_name,
    describe_reason,
    format_count,
    format_duration_ms,
    format_finish_time,
    format_frequency_hz,
    format_interval_average,
    format_interval_ms,
)
from ui.task_form import TaskForm
from ui.tray import TrayIcon


class HotkeyLike(Protocol):
    @property
    def active(self) -> bool: ...

    def start(self, hotkey_text: str, callback: Callable[[], None]) -> bool: ...

    def stop(self) -> None: ...


class SessionMonitorLike(Protocol):
    def stop(self) -> None: ...


class _CalibrationCancelled(Exception):
    pass


APP_STYLE = """
QMainWindow, QWidget#Central { background: #f3f5fa; }
QLabel#TitleLabel { font-size: 22px; font-weight: 700; color: #1e293b; }
QLabel#SubtitleLabel { color: #64748b; font-size: 12px; }
QLabel#WarningBanner {
  background: #fff7ed; color: #9a3412; border: 1px solid #fed7aa;
  border-radius: 10px; padding: 10px 12px;
}
QFrame#TaskCard { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 18px; }
QLabel#PreviewLabel { color: #4338ca; font-weight: 600; }
QLabel#RangeHint { color: #64748b; font-size: 11px; }
QLabel#StatusLabel { font-size: 14px; font-weight: 600; color: #334155; padding: 4px 0; }
QLabel#CalibrationStatus { color: #475569; font-size: 11px; }
QLabel#StatTitle { color: #64748b; font-size: 11px; }
QLabel#StatValue { color: #0f172a; font-size: 13px; font-weight: 600; }
QLabel#SectionLabel { color: #334155; font-size: 13px; font-weight: 600; }
QLabel#HintLabel { color: #64748b; font-size: 11px; }
QPushButton {
  background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px;
  padding: 8px 14px; color: #334155; font-weight: 600;
}
QPushButton:hover { background: #f8fafc; }
QPushButton:disabled { color: #94a3b8; background: #f8fafc; border-color: #e2e8f0; }
QPushButton#StartButton { background: #4f46e5; border-color: #4f46e5; color: white; }
QPushButton#StartButton:hover { background: #4338ca; }
QPushButton#StartButton:disabled { background: #c7d2fe; border-color: #c7d2fe; color: #eef2ff; }
QPushButton#StopButton { background: #ef4444; border-color: #ef4444; color: white; }
QPushButton#StopButton:hover { background: #dc2626; }
QPushButton#StopButton:disabled { background: #fecaca; border-color: #fecaca; color: #fff1f2; }
QPushButton#LinkButton {
  border: none; background: transparent; color: #4f46e5; padding: 2px 4px; font-weight: 500;
}
QPushButton#LinkButton:hover { text-decoration: underline; }
QPushButton#ReuseButton { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }
QProgressBar { border: none; border-radius: 6px; background: #e2e8f0; height: 14px; }
QProgressBar::chunk { border-radius: 6px; background: #6366f1; }
QSpinBox, QDoubleSpinBox, QComboBox {
  background: white; border: 1px solid #cbd5e1; border-radius: 6px;
  padding: 5px 8px; min-height: 22px; color: #0f172a;
}
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border: 1px solid #6366f1; }
QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
  background: #f8fafc; color: #94a3b8;
}
QSpinBox::up-button, QDoubleSpinBox::up-button {
  subcontrol-origin: border; subcontrol-position: top right; width: 22px;
  border: none; border-left: 1px solid #e2e8f0;
  border-top-right-radius: 6px; background: transparent;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
  subcontrol-origin: border; subcontrol-position: bottom right; width: 22px;
  border: none; border-left: 1px solid #e2e8f0;
  border-bottom-right-radius: 6px; background: transparent;
}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
  background: #f1f5f9;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
  image: url(:/qt-project.org/styles/commonstyle/images/arrow-up-16.png);
  width: 10px; height: 10px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
  image: url(:/qt-project.org/styles/commonstyle/images/arrow-down-16.png);
  width: 10px; height: 10px;
}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {
  image: none;
}
"""


class MainWindow(QMainWindow):
    """主窗口：统一管理任务控制器、校准、托盘和全局事件入口。"""

    # 控制器运行在其他线程，所有界面更新都通过这些 Qt 信号排队回到主线程。
    progress_signal = Signal(object)
    state_signal = Signal(int, object, object, str)
    calibration_done_signal = Signal(object, object, str)

    def __init__(
        self,
        *,
        store: TaskStore,
        settings: SettingsStore,
        clock: Clock,
        hotkey: HotkeyLike,
        channel_provider_builder: Callable[
            [Callable[[], int]],
            Callable[[ChannelKind, str], Channel],
        ],
        session_probe: Callable[[], str | None] | None = None,
        sleep_guard_factory: Callable[[], SleepGuardLike] | None = None,
        app_version: str = APP_VERSION,
        icon: QIcon | None = None,
        enable_tray: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        # 外部注入的依赖：便于测试时替换假通道、假热键和假时钟。
        self._store = store
        self._settings = settings
        self._clock = clock
        self._hotkey = hotkey
        self._session_probe = session_probe
        self._sleep_guard_factory = sleep_guard_factory
        self._app_version = app_version
        self._icon = icon or QIcon()
        self._enable_tray = enable_tray

        # 当前任务的界面快照；_display_task_id 用于过滤旧任务迟到的进度信号。
        self._controller: TaskController | None = None
        self._current_spec: TaskSpec | None = None
        self._display_task_id: int | None = None
        self._last_progress: TaskProgress | None = None
        self._last_status: TaskStatus = TaskStatus.IDLE
        self._last_finished_record: TaskRecord | None = None
        self._session_monitor: SessionMonitorLike | None = None
        self._tray: TrayIcon | None = None

        # 校准流程的状态：倒计时、后台发送线程和取消事件。
        self._calibration_in_progress = False
        self._calibration_request: tuple[ChannelKind, str] | None = None
        self._calibration_cancel = threading.Event()
        self._calibration_thread: threading.Thread | None = None
        self._shutting_down = False

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(self._icon)
        self.setMinimumSize(980, 650)
        self.resize(1080, 720)
        self.setStyleSheet(APP_STYLE)

        # 先创建界面（点击垫需要真实 HWND），再把原生句柄交给通道工厂。
        self._build_ui()
        self._channel_provider = channel_provider_builder(self.click_pad.native_hwnd)
        self._build_tray()

        # 跨线程信号连接；校准也通过后台线程发送样本，避免界面卡顿。
        self.progress_signal.connect(self._on_progress)
        self.state_signal.connect(self._on_state)
        self.calibration_done_signal.connect(self._on_calibration_done)

        self._calibration_timer = QTimer(self)
        self._calibration_timer.setSingleShot(True)
        self._calibration_timer.timeout.connect(self._launch_calibration_worker)

        self._preferences_timer = QTimer(self)
        self._preferences_timer.setSingleShot(True)
        self._preferences_timer.timeout.connect(lambda: self._persist_form_preferences())

        self.form.specChanged.connect(self._on_form_changed)
        self._refresh_hotkey_label()
        self._load_initial_state()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        # 整体布局：顶部标题和风险提示，下方一张任务卡，卡内左侧任务、右侧点击垫。
        central = QWidget(self)
        central.setObjectName("Central")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        title = QLabel(APP_NAME, central)
        title.setObjectName("TitleLabel")
        subtitle = QLabel("任务式补充输入 · 到数即停 · 暂停不欠账", central)
        subtitle.setObjectName("SubtitleLabel")
        outer.addWidget(title)
        outer.addWidget(subtitle)

        warning = QLabel(
            "仅限普通桌面场景手动使用，请遵守官方规则；本工具不保证账号安全，也不提供绕过计数的办法。"
            "首次使用、更换通道或 Tappo / 工具更新后都必须重新校准。",
            central,
        )
        warning.setObjectName("WarningBanner")
        warning.setWordWrap(True)
        outer.addWidget(warning)

        # 任务卡左侧放参数、进度和控制按钮，右侧放鼠标垫通道专用的点击垫。
        card = QFrame(central)
        card.setObjectName("TaskCard")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.setSpacing(22)

        left = QVBoxLayout()
        left.setSpacing(12)
        self.form = TaskForm(card)
        left.addWidget(self.form)

        calibration_row = QHBoxLayout()
        # 校准状态对两种通道分别显示，旁边是当前的校准入口。
        calibration_row.setSpacing(10)
        self.calibration_status_label = QLabel(card)
        self.calibration_status_label.setObjectName("CalibrationStatus")
        self.calibration_status_label.setWordWrap(True)
        self.calibration_button = QPushButton("校准当前通道", card)
        self.calibration_button.setObjectName("SecondaryButton")
        self.calibration_button.clicked.connect(self._on_calibrate_clicked)
        calibration_row.addWidget(self.calibration_status_label, 1)
        calibration_row.addWidget(self.calibration_button)
        left.addLayout(calibration_row)

        self.status_label = QLabel("就绪：请先校准所选通道，再填写并开始任务。", card)
        self.status_label.setObjectName("StatusLabel")
        self.status_label.setWordWrap(True)
        left.addWidget(self.status_label)

        self.progress_bar = QProgressBar(card)
        # 进度条只显示比例，详细数字在下方统计区中展示。
        self.progress_bar.setTextVisible(False)
        left.addWidget(self.progress_bar)

        stats = QGridLayout()
        # 两列统计项：总数/已发送、剩余/已用时、预计剩余/平均间隔、预计完成/跳过槽。
        stats.setHorizontalSpacing(14)
        stats.setVerticalSpacing(6)
        self.total_value = self._add_stat(stats, 0, 0, "总数", card)
        self.sent_value = self._add_stat(stats, 0, 2, "已发送", card)
        self.remaining_value = self._add_stat(stats, 1, 0, "剩余", card)
        self.elapsed_value = self._add_stat(stats, 1, 2, "已用时", card)
        self.eta_value = self._add_stat(stats, 2, 0, "预计剩余", card)
        self.average_value = self._add_stat(stats, 2, 2, "最近 100 次平均间隔", card)
        self.finish_value = self._add_stat(stats, 3, 0, "预计完成", card)
        self.skipped_value = self._add_stat(stats, 3, 2, "跳过 / 已补发", card)
        left.addLayout(stats)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.start_button = QPushButton("开始", card)
        # 开始、暂停、继续、停止的可用性完全由 _refresh_controls 统一计算。
        self.start_button.setObjectName("StartButton")
        self.start_button.clicked.connect(self._on_start_clicked)
        self.pause_button = QPushButton("暂停", card)
        self.pause_button.setObjectName("PauseButton")
        self.pause_button.clicked.connect(self._on_pause_clicked)
        self.continue_button = QPushButton("继续", card)
        self.continue_button.setObjectName("ContinueButton")
        self.continue_button.clicked.connect(self._on_continue_clicked)
        self.stop_button = QPushButton("停止", card)
        self.stop_button.setObjectName("StopButton")
        self.stop_button.clicked.connect(self._on_stop_clicked)
        self.reuse_button = QPushButton("以剩余次数新建…", card)
        self.reuse_button.setObjectName("ReuseButton")
        self.reuse_button.clicked.connect(self._on_reuse_clicked)
        self.reuse_button.setVisible(False)
        for button in (
            self.start_button,
            self.pause_button,
            self.continue_button,
            self.stop_button,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.reuse_button)
        left.addLayout(buttons)

        footer = QHBoxLayout()
        # 底部显示今日统计和急停热键，不提供任何隐藏的每日硬上限。
        self.today_label = QLabel(card)
        self.today_label.setObjectName("HintLabel")
        footer.addWidget(self.today_label)
        footer.addStretch(1)
        self.hotkey_label = QLabel(card)
        self.hotkey_label.setObjectName("HintLabel")
        self.change_hotkey_button = QPushButton("修改", card)
        self.change_hotkey_button.setObjectName("LinkButton")
        self.change_hotkey_button.clicked.connect(self._on_change_hotkey_clicked)
        footer.addWidget(self.hotkey_label)
        footer.addWidget(self.change_hotkey_button)
        left.addLayout(footer)
        left.addStretch(1)

        right = QVBoxLayout()
        # 点击垫是无业务功能的原生窗口区域，只作为鼠标垫通道的落点。
        right.setSpacing(8)
        pad_title = QLabel("点击垫（仅鼠标垫通道使用）", card)
        pad_title.setObjectName("SectionLabel")
        right.addWidget(pad_title)
        self.click_pad = ClickPad(card)
        right.addWidget(self.click_pad, 1)
        pad_hint = QLabel(
            "鼠标垫通道：每次发送前都会检查光标是否在垫内、垫子可见且未被遮挡；鼠标试图移出时会被拦下并自动暂停。"
            "辅助键通道：不占用鼠标，请先确认该键没有被其他程序绑定。",
            card,
        )
        pad_hint.setObjectName("HintLabel")
        pad_hint.setWordWrap(True)
        right.addWidget(pad_hint)

        card_layout.addLayout(left, 3)
        card_layout.addLayout(right, 2)
        outer.addWidget(card, 1)

    @staticmethod
    def _add_stat(
        grid: QGridLayout,
        row: int,
        column: int,
        title: str,
        parent: QWidget,
    ) -> QLabel:
        # 生成“标题标签 + 数值标签”的一对统计控件，返回数值标签供更新。
        title_label = QLabel(title, parent)
        title_label.setObjectName("StatTitle")
        value_label = QLabel("—", parent)
        value_label.setObjectName("StatValue")
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(title_label, row, column)
        grid.addWidget(value_label, row, column + 1)
        return value_label

    def _build_tray(self) -> None:
        # 系统没有托盘或测试环境关闭托盘时不创建图标。
        if not self._enable_tray or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = TrayIcon(self._icon, self)
        tray.show_requested.connect(self._show_from_tray)
        tray.pause_requested.connect(self._on_pause_clicked)
        tray.resume_requested.connect(self._on_continue_clicked)
        tray.stop_requested.connect(self._on_stop_clicked)
        tray.quit_requested.connect(self.close)
        tray.show()
        self._tray = tray

    def _show_from_tray(self) -> None:
        # 从托盘恢复窗口时同时激活到前台，方便用户立即操作。
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------- initial state
    def _load_initial_state(self) -> None:
        # 启动时恢复最近一条未完成任务；只恢复为暂停，不自动开始发送。
        self._refresh_today_sent()
        self._refresh_hotkey_label()
        self._load_form_preferences()
        record = self._store.latest_resumable_task()
        if record is not None and record.status is not TaskStatus.PAUSED:
            # 正常情况下 app 启动时已经恢复；这里作为界面单独启动时的兜底。
            self._store.recover_interrupted()
            record = self._store.latest_resumable_task()
        if record is not None:
            # 恢复的任务参数只读，需先通过校准才能点击“继续”。
            self.form.set_spec(record.spec)
            self.form.set_editable(False)
            self._refresh_calibration_status()
            self._create_controller(record)
            self._last_progress = self._progress_from_record(record)
            self._update_progress_display(self._last_progress)
            self._last_status = record.status
            self._set_paused_status_text(record)
            self._refresh_controls()
            self._update_tray()
            return
        self._last_status = TaskStatus.IDLE
        self._refresh_calibration_status()
        # 没有可恢复任务：显示空闲状态和当前表单参数的零进度。
        self.status_label.setText("就绪：请先校准所选通道，再填写并开始任务。")
        try:
            spec = self.form.spec()
        except ValueError:
            spec = None
        if spec is not None:
            self._current_spec = spec
            self._show_idle_progress(spec)
        self.form.set_editable(True)
        self._refresh_controls()
        self._update_tray()

    def _load_form_preferences(self) -> None:
        # 读取上次关闭时保存的表单选择；记录损坏或超出范围时保留表单默认值。
        try:
            preferences = self._settings.get_task_preferences()
            spec = TaskSpec(
                total_count=int(preferences["total_count"]),
                interval_ms=int(preferences["interval_ms"]),
                channel=ChannelKind(str(preferences["channel"])),
                helper_key=str(preferences["helper_key"]),
            )
        except (KeyError, TypeError, ValueError):
            return
        self.form.set_spec(spec)

    def _persist_form_preferences(self, spec: TaskSpec | None = None) -> None:
        # 保存当前表单选择；先及时落盘，再继续任务创建或退出清理。
        current_spec = spec if spec is not None else self._current_form_spec()
        if current_spec is None:
            return
        try:
            self._settings.set_task_preferences(
                total_count=current_spec.total_count,
                interval_ms=current_spec.interval_ms,
                channel=current_spec.channel.value,
                helper_key=current_spec.helper_key,
            )
        except Exception:
            pass

    def _progress_from_record(self, record: TaskRecord) -> TaskProgress:
        # 从数据库快照生成界面进度；恢复后已用时从 0 重新累计。
        return TaskProgress(
            task_id=record.id,
            total=record.spec.total_count,
            sent=record.sent_count,
            remaining=record.remaining,
            elapsed_ms=0,
            estimated_remaining_ms=record.remaining * record.spec.interval_ms,
        )

    def _create_controller(self, record: TaskRecord) -> TaskController:
        # 通道实例按需从 provider 获取；鼠标垫通道会被所有任务复用。
        channel = self._channel_provider(record.spec.channel, record.spec.helper_key)
        sleep_guard = self._sleep_guard_factory() if self._sleep_guard_factory is not None else None
        task_id = record.id

        def state_callback(status: TaskStatus, reason: str | None, message: str) -> None:
            # 把任务编号一起传给界面，避免旧任务的迟到状态覆盖新任务。
            self.state_signal.emit(task_id, status, reason, message)

        controller = TaskController(
            clock=self._clock,
            store=self._store,
            task=record,
            channel=channel,
            countdown_seconds=COUNTDOWN_SECONDS,
            session_check=self._session_probe,
            sleep_guard=sleep_guard,
            on_progress=self.progress_signal.emit,
            on_state=state_callback,
        )
        self._controller = controller
        self._current_spec = record.spec
        self._display_task_id = record.id
        self._last_progress = self._progress_from_record(record)
        return controller

    # ------------------------------------------------------------- formatting
    def _refresh_calibration_status(self) -> None:
        # 同时显示鼠标垫通道和当前所选辅助键的校准状态。
        helper_key = self.form.helper_key()
        mouse_text = self._calibration_record_text("mouse_pad", "鼠标垫通道")
        helper_text = self._calibration_record_text(
            calibration_key(ChannelKind.HELPER_KEY, helper_key),
            f"辅助键通道（{helper_key}）",
        )
        self.calibration_status_label.setText(f"{mouse_text}\n{helper_text}")

    def _calibration_record_text(self, key: str, label: str) -> str:
        # 根据通过状态、工具版本和日期生成状态说明。
        calibrations = self._settings.load().get("calibrations", {})
        record = calibrations.get(key) if isinstance(calibrations, dict) else None
        if not isinstance(record, dict):
            return f"{label}：未校准"
        if record.get("passed") is not True:
            return f"{label}：校验未通过，需重新校准"
        if record.get("tool_version") != self._app_version:
            return f"{label}：工具已更新，需重新校准"
        date = str(record.get("calibrated_at", ""))[:10]
        return f"{label}：已校准（{date}）" if date else f"{label}：已校准"

    def _refresh_today_sent(self) -> None:
        # 今日发送量只读展示；程序不会据此阻止任务开始。
        count = self._store.today_sent()
        self.today_label.setText(f"今日工具已发送：{format_count(count)} 次（仅统计，不设上限）")

    def _refresh_hotkey_label(self) -> None:
        self.hotkey_label.setText(f"急停热键：{self._settings.get_hotkey()}")

    def _refresh_controls(self) -> None:
        # 根据任务状态统一刷新所有按钮、表单和校准按钮的可用性。
        controller = self._controller
        status = controller.status if controller is not None else TaskStatus.IDLE
        if status.is_terminal:
            controller = None
            status = TaskStatus.IDLE
        calibrating = self._calibration_in_progress
        shutting = self._shutting_down
        active = controller is not None and status.is_active
        running = status in (TaskStatus.COUNTDOWN, TaskStatus.RUNNING)
        paused = status is TaskStatus.PAUSED

        if calibrating or shutting:
            # 校准或退出期间冻结所有任务操作，防止状态交叉。
            self.form.set_editable(False)
            self.start_button.setEnabled(False)
            self.pause_button.setEnabled(False)
            self.continue_button.setEnabled(False)
            self.stop_button.setEnabled(False)
            self.calibration_button.setEnabled(False)
            self.change_hotkey_button.setEnabled(False)
            self.reuse_button.setEnabled(False)
            return

        self.change_hotkey_button.setEnabled(not active)
        self.calibration_button.setEnabled(not running)
        self.form.set_editable(not active)
        self.reuse_button.setVisible(
            self._last_finished_record is not None and not active
        )
        self.reuse_button.setEnabled(self._last_finished_record is not None and not active)

        if running:
            # 倒计时/运行中：允许暂停和停止，不允许修改参数。
            self.start_button.setEnabled(False)
            self.pause_button.setEnabled(True)
            self.continue_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            return
        if paused and controller is not None:
            # 暂停中：只有当前通道仍通过校准时才允许继续。
            paused_spec = controller.spec
            calibrated = self._settings.is_calibrated(
                calibration_key(paused_spec.channel, paused_spec.helper_key),
                self._app_version,
            )
            self.start_button.setEnabled(False)
            self.pause_button.setEnabled(False)
            self.continue_button.setEnabled(calibrated)
            self.stop_button.setEnabled(True)
            return
        idle_spec = self._current_form_spec()
        # 空闲/终态后回到表单编辑，仅在校准有效时允许开始新任务。
        calibrated = idle_spec is not None and self._is_calibrated_for_spec(idle_spec)
        self.start_button.setEnabled(calibrated)
        self.pause_button.setEnabled(False)
        self.continue_button.setEnabled(False)
        self.stop_button.setEnabled(False)

    def _current_form_spec(self) -> TaskSpec | None:
        # 表单参数不合法时返回 None，由调用方显示警告。
        try:
            return self.form.spec()
        except ValueError:
            return None

    def _is_calibrated_for_spec(self, spec: TaskSpec) -> bool:
        # 校准记录必须同时匹配通道/辅助键和当前工具版本。
        return self._settings.is_calibrated(
            calibration_key(spec.channel, spec.helper_key),
            self._app_version,
        )

    # ------------------------------------------------------------- progress
    def _show_idle_progress(self, spec: TaskSpec) -> None:
        # 空闲状态或表单变化时，用当前参数显示零进度和预计耗时。
        self._last_progress = None
        self.progress_bar.setRange(0, spec.total_count)
        self.progress_bar.setValue(0)
        self.total_value.setText(format_count(spec.total_count))
        self.sent_value.setText(format_count(0))
        self.remaining_value.setText(format_count(spec.total_count))
        self.elapsed_value.setText(format_duration_ms(0))
        self.eta_value.setText(format_duration_ms(spec.expected_duration_ms))
        self.average_value.setText("—")
        self.finish_value.setText(format_finish_time(datetime.now(), spec.expected_duration_ms))
        self.skipped_value.setText("0 / 0")

    def _update_progress_display(self, progress: TaskProgress) -> None:
        # 把控制器发来的进度快照写入所有统计标签，预计完成时间按当前时刻推算。
        self.progress_bar.setRange(0, max(1, progress.total))
        self.progress_bar.setValue(min(progress.sent, progress.total))
        self.total_value.setText(format_count(progress.total))
        self.sent_value.setText(format_count(progress.sent))
        self.remaining_value.setText(format_count(progress.remaining))
        self.elapsed_value.setText(format_duration_ms(progress.elapsed_ms))
        self.eta_value.setText(format_duration_ms(progress.estimated_remaining_ms))
        self.average_value.setText(
            format_interval_average(progress.average_interval_ms, progress.deviation_ms)
        )
        self.finish_value.setText(
            format_finish_time(datetime.now(), progress.estimated_remaining_ms)
        )
        self.skipped_value.setText(
            f"{format_count(progress.skipped_slots)} / "
            f"{format_count(progress.compensated_slots)}"
        )

    def _on_progress(self, progress: TaskProgress) -> None:
        # 忽略退出过程或旧任务的进度，防止覆盖当前显示。
        if self._shutting_down:
            return
        if self._display_task_id is None or progress.task_id != self._display_task_id:
            return
        self._last_progress = progress
        self._update_progress_display(progress)
        self._update_tray()

    # ------------------------------------------------------------- state
    def _on_form_changed(self) -> None:
        # 用户修改参数后刷新校准提示；只有在没有活动任务时才重置进度预览。
        self._refresh_calibration_status()
        if self._controller is None and not self._calibration_in_progress:
            spec = self._current_form_spec()
            if spec is not None:
                self._last_status = TaskStatus.IDLE
                self._current_spec = spec
                self._show_idle_progress(spec)
                self._update_tray()
                # 短暂延迟后保存，避免连续调整数字时频繁写设置文件。
                self._preferences_timer.start(300)
        self._refresh_controls()

    def _set_paused_status_text(self, record: TaskRecord) -> None:
        # 暂停原因来自持久化记录；异常恢复产生的保守扣除要明确告诉用户。
        reason = describe_reason(record.stop_reason)
        text = f"已暂停：{reason}" if reason else "已暂停"
        if record.conservative_deduction > 0:
            text += f"（因上次异常中断保守扣除 {format_count(record.conservative_deduction)} 次）"
        self.status_label.setText(text)

    def _on_state(
        self,
        task_id: int,
        status: TaskStatus,
        reason: str | None,
        message: str,
    ) -> None:
        # 状态回调在主线程执行；根据终态/暂停/运行状态更新界面和托盘。
        if self._shutting_down:
            return
        if task_id != self._display_task_id:
            return
        controller = self._controller
        spec: TaskSpec | None = controller.spec if controller is not None else self._current_spec
        self._last_status = status

        if status is TaskStatus.COUNTDOWN:
            text = "倒计时 3 秒后开始"
            if spec is not None and spec.channel is ChannelKind.MOUSE_PAD:
                text += "：请把鼠标放进点击垫。"
            self.status_label.setText(text)
        elif status is TaskStatus.RUNNING:
            channel_name = (
                channel_display_name(spec.channel, spec.helper_key) if spec is not None else ""
            )
            self.status_label.setText(f"运行中（{channel_name}）")
        elif status is TaskStatus.PAUSED:
            try:
                record = self._store.get_task(task_id)
            except Exception:
                record = None
            if record is not None:
                self._set_paused_status_text(record)
            else:
                reason_text = describe_reason(reason)
                self.status_label.setText(f"已暂停：{reason_text}" if reason_text else "已暂停")
        elif status is TaskStatus.COMPLETED:
            self.status_label.setText(message or "任务完成")
        elif status is TaskStatus.STOPPED:
            reason_text = describe_reason(reason)
            self.status_label.setText(f"已停止：{reason_text}" if reason_text else "已停止")
        elif status is TaskStatus.FAILED:
            reason_text = describe_reason(reason)
            self.status_label.setText(f"任务失败：{reason_text}")
        else:
            self.status_label.setText(message)

        if status is TaskStatus.PAUSED:
            self._refresh_today_sent()
        if status.is_terminal:
            # 终态后注销热键、刷新今日统计、清理控制器引用并重新启用表单。
            record = None
            try:
                record = self._store.get_task(task_id)
            except Exception:
                record = None
            if record is not None and record.remaining > 0 and status in (
                TaskStatus.STOPPED,
                TaskStatus.FAILED,
            ):
                self._last_finished_record = record
            else:
                self._last_finished_record = None
            self._hotkey.stop()
            self._refresh_today_sent()
            if status is TaskStatus.COMPLETED:
                # 完成通知通过托盘消息和任务栏闪烁提示；不会自动开箱或续跑。
                sent = record.sent_count if record is not None else (
                    self._last_progress.sent if self._last_progress is not None else 0
                )
                self._notify_completed(sent)
                self._last_finished_record = None
            self._controller = None
            self._refresh_controls()
            self._update_tray()
            return

        self._refresh_controls()
        self._update_tray()

    def _notify_completed(self, sent: int) -> None:
        # 托盘消息在窗口最小化时也能提醒用户任务已结束。
        message = f"任务完成，已发送 {format_count(sent)} 次。"
        if self._tray is not None:
            self._tray.showMessage(
                APP_NAME,
                message,
                QSystemTrayIcon.MessageIcon.Information,
                6000,
            )
        QApplication.alert(self, 0)

    def _update_tray(self) -> None:
        # 托盘提示要明确显示运行/暂停/完成状态和发送进度。
        tray = self._tray
        if tray is None:
            return
        status = self._controller.status if self._controller is not None else self._last_status
        spec = self._current_spec
        sent = self._last_progress.sent if self._last_progress is not None else 0
        total = spec.total_count if spec is not None else 0
        channel = (
            channel_display_name(spec.channel, spec.helper_key) if spec is not None else ""
        )
        if status is TaskStatus.RUNNING:
            tooltip = f"{APP_NAME} — 运行中（{channel}）{format_count(sent)}/{format_count(total)}"
        elif status is TaskStatus.COUNTDOWN:
            tooltip = f"{APP_NAME} — 倒计时（{channel}）"
        elif status is TaskStatus.PAUSED:
            tooltip = f"{APP_NAME} — 已暂停（{channel}）{format_count(sent)}/{format_count(total)}"
        elif status is TaskStatus.COMPLETED:
            tooltip = f"{APP_NAME} — 已完成 {format_count(sent)}/{format_count(total)}"
        elif status is TaskStatus.STOPPED:
            tooltip = f"{APP_NAME} — 已停止"
        elif status is TaskStatus.FAILED:
            tooltip = f"{APP_NAME} — 任务失败"
        else:
            tooltip = APP_NAME
        tray.set_tooltip(tooltip)
        tray.update_actions(status)

    # ------------------------------------------------------------- buttons
    def _ensure_hotkey_registered(self, *, show_error: bool) -> bool:
        # 急停热键注册失败时不允许开始；恢复任务时也复用同一检查。
        if self._hotkey.active:
            return True
        hotkey_text = self._settings.get_hotkey()
        ok = self._hotkey.start(hotkey_text, self._on_emergency_hotkey)
        if not ok:
            error = getattr(self._hotkey, "last_error", None) or "未知错误"
            if show_error:
                QMessageBox.critical(
                    self,
                    "急停热键注册失败",
                    f"无法注册全局急停热键 {hotkey_text}：{error}\n\n任务未开始。"
                    "请修改热键，或关闭占用该组合键的程序后再试。",
                )
        return ok

    def _confirm_long_task(self, spec: TaskSpec) -> bool:
        # 长任务二次确认：参数、通道、预计完成时刻和电源/锁屏提醒一次说清。
        finish = format_finish_time(datetime.now(), spec.expected_duration_ms)
        channel = channel_display_name(spec.channel, spec.helper_key)
        lines = [
            "即将开始一个长任务：",
            f"通道：{channel}",
            f"总次数：{format_count(spec.total_count)} 次",
            f"间隔：{format_interval_ms(spec.interval_ms)}（{format_frequency_hz(spec.frequency_hz)}）",
            f"预计耗时：约 {format_duration_ms(spec.expected_duration_ms)}",
            f"预计完成时间：{finish}",
            "",
        ]
        if spec.channel is ChannelKind.MOUSE_PAD:
            # 鼠标垫通道额外提醒长时间占用鼠标的实际限制。
            lines.append("鼠标垫通道下，鼠标需要一直留在点击垫内；移出会自动暂停。")
        else:
            lines.append("请确认辅助键没有被其他程序绑定为快捷键。")
        lines.append(
            "工具只请求防止空闲睡眠，不会也不能绕过锁屏或电源策略；"
            "长任务前请自行安排电源设置。"
        )
        lines.append("期间请勿关闭电脑、锁屏或休眠；任务完成或停止后不会自动续跑。")
        lines.append("")
        lines.append("确定要开始吗？")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("确认长任务")
        box.setText("请确认任务参数")
        box.setInformativeText("\n".join(lines))
        confirm = box.addButton("确认开始", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is confirm

    def _on_start_clicked(self) -> None:
        # 开始流程：参数校验 → 通道校准 → 长任务确认 → 注册急停热键 → 创建任务。
        if self._controller is not None and self._controller.status.is_active:
            return
        if self._calibration_in_progress:
            return
        spec = self._current_form_spec()
        if spec is None:
            QMessageBox.warning(self, "参数无效", "任务参数不在允许范围内，请检查总次数与间隔。")
            return
        self._preferences_timer.stop()
        self._persist_form_preferences(spec)
        if not self._is_calibrated_for_spec(spec):
            QMessageBox.warning(
                self,
                "通道未校准",
                "当前通道尚未通过校准，无法开始任务。\n请先点击“校准当前通道”。",
            )
            return
        if spec.needs_long_task_confirmation and not self._confirm_long_task(spec):
            return
        if not self._ensure_hotkey_registered(show_error=True):
            return

        record: TaskRecord | None = None
        try:
            record = self._store.create_task(spec, TaskStatus.COUNTDOWN)
            controller = self._create_controller(record)
            self._last_finished_record = None
            self._current_spec = spec
            self._last_status = TaskStatus.COUNTDOWN
            self.form.set_spec(spec)
            self.form.set_editable(False)
            self._show_idle_progress(spec)
            controller.start()
        except Exception as exc:  # noqa: BLE001
            # 创建失败时回滚已建任务并注销热键，避免留下活动记录。
            if record is not None:
                try:
                    self._store.settle(
                        record.id,
                        0,
                        status=TaskStatus.STOPPED,
                        stop_reason=StopReason.INTERNAL_ERROR.value,
                    )
                except Exception:
                    pass
            self._controller = None
            self._hotkey.stop()
            QMessageBox.critical(self, "开始失败", f"无法开始任务：{exc}")
            self._refresh_controls()

    def _on_pause_clicked(self) -> None:
        # 暂停按钮只在任务仍处于倒计时或运行状态时生效。
        controller = self._controller
        if controller is not None and controller.status in (
            TaskStatus.COUNTDOWN,
            TaskStatus.RUNNING,
        ):
            controller.pause(StopReason.USER_PAUSED.value, "用户暂停")

    def _on_continue_clicked(self) -> None:
        # 继续前重新检查校准和热键；失败时保持暂停而不是强行开始。
        controller = self._controller
        if controller is None or controller.status is not TaskStatus.PAUSED:
            return
        if self._calibration_in_progress:
            return
        spec = controller.spec
        if not self._is_calibrated_for_spec(spec):
            QMessageBox.warning(
                self,
                "通道未校准",
                "当前通道尚未通过校准，无法继续任务。\n请先点击“校准当前通道”。",
            )
            return
        if not self._ensure_hotkey_registered(show_error=True):
            return
        try:
            controller.resume()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "无法继续", f"无法继续任务：{exc}")

    def _on_stop_clicked(self) -> None:
        # 停止会结束当前任务；未完成记录可稍后按剩余次数新建。
        controller = self._controller
        if controller is not None and controller.status.is_active:
            controller.stop(StopReason.USER_STOPPED.value, "用户停止")

    def _on_reuse_clicked(self) -> None:
        # 以剩余次数新建需要再次确认，只填写表单，不会自动开始。
        record = self._last_finished_record
        if record is None or self._controller is not None:
            return
        remaining = record.remaining
        if remaining <= 0:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("以剩余次数新建")
        box.setText(f"将剩余 {format_count(remaining)} 次作为一个新任务？")
        box.setInformativeText(
            "间隔、通道和辅助键沿用刚才的任务。\n"
            "这不会自动开始；填写后仍需手动点击“开始”，届时会按新任务规则再次确认。"
        )
        reuse = box.addButton("确认新建", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not reuse:
            return
        self.form.set_spec(
            TaskSpec(
                total_count=remaining,
                interval_ms=record.spec.interval_ms,
                channel=record.spec.channel,
                helper_key=record.spec.helper_key,
            )
        )
        self._last_finished_record = None
        self._on_form_changed()

    def _on_change_hotkey_clicked(self) -> None:
        # 运行或暂停期间不允许修改急停热键，避免用户失去急停手段。
        controller = self._controller
        if controller is not None and controller.status.is_active:
            QMessageBox.information(
                self,
                "不能修改",
                "任务运行或暂停期间不能修改急停热键，请先停止任务。",
            )
            return
        current = self._settings.get_hotkey()
        text, ok = QInputDialog.getText(
            self,
            "修改急停热键",
            "格式示例：Ctrl+Alt+X（支持 Ctrl/Alt/Shift/Win + 字母、数字或 F1～F24）",
            text=current,
        )
        if not ok:
            return
        hotkey_text = text.strip()
        try:
            # 延迟导入平台层解析器，只在用户编辑热键时加载 Win32 模块。
            from platform_win.hotkey import HotkeyParseError, parse_hotkey

            parse_hotkey(hotkey_text)
        except ImportError:
            pass
        except HotkeyParseError as exc:
            QMessageBox.warning(self, "热键无效", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "热键无效", f"无法解析热键：{exc}")
            return
        if self._hotkey.active:
            self._hotkey.stop()
        self._settings.set_hotkey(hotkey_text)
        self._refresh_hotkey_label()

    # ------------------------------------------------------------- calibration
    def _confirm_calibration(self, channel: ChannelKind, helper_key: str) -> bool:
        # 校准前先让用户记下 Tappo 当前累计数，并说明倒计时和鼠标垫要求。
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("校准通道")
        box.setText(f"即将校准：{channel_display_name(channel, helper_key)}")
        text = (
            f"校准会发送 {CALIBRATION_COUNT} 次模拟输入（间隔 0.1 秒），然后等待 2 秒。\n"
            "请先关闭其他会输入的程序，查看 Tappo 设置页当前的累计点击数。\n"
            "点击“开始校准”后倒计时 3 秒。"
        )
        if channel is ChannelKind.MOUSE_PAD:
            text += "鼠标垫通道请在倒计时结束前把鼠标放进点击垫。"
        text += "\n\nTappo 或工具更新后，两条通道都需要重新校准。"
        box.setInformativeText(text)
        start = box.addButton("开始校准", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is start

    def _on_calibrate_clicked(self) -> None:
        # 校准入口：校验当前表单、弹出说明、进入 3 秒倒计时再由计时器触发发送。
        if self._calibration_in_progress:
            return
        controller = self._controller
        if controller is not None and controller.status in (
            TaskStatus.COUNTDOWN,
            TaskStatus.RUNNING,
        ):
            return
        spec = self._current_form_spec()
        if spec is None:
            QMessageBox.warning(self, "参数无效", "当前任务参数无效，无法校准。")
            return
        if not self._confirm_calibration(spec.channel, spec.helper_key):
            return
        self._calibration_in_progress = True
        # 记录本次校准目标，防止倒计时期间界面切换通道导致校准对象错乱。
        self._calibration_request = (spec.channel, spec.helper_key)
        self._calibration_cancel.clear()
        self._refresh_controls()
        text = (
            "3 秒后发送 10 次校准输入"
            + ("，请把鼠标放进点击垫。" if spec.channel is ChannelKind.MOUSE_PAD else "。")
        )
        self.status_label.setText(f"准备校准{channel_display_name(spec.channel, spec.helper_key)}：{text}")
        self._calibration_timer.start(3000)

    def _launch_calibration_worker(self) -> None:
        # 在后台线程发送 10 次样本，避免等待 2 秒期间界面无响应。
        request = self._calibration_request
        if not self._calibration_in_progress or request is None:
            return
        if self._calibration_cancel.is_set():
            return
        channel_kind, helper_key = request
        try:
            channel = self._channel_provider(channel_kind, helper_key)
        except Exception as exc:  # noqa: BLE001
            self._finish_calibration_failure(channel_kind, helper_key, str(exc))
            return
        self.status_label.setText(
            f"正在校准{channel_display_name(channel_kind, helper_key)}：发送 10 次后等待 2 秒…"
        )

        def worker() -> None:
            # 用取消事件等待，关闭窗口时可以尽快停止校准线程。
            def sleep_fn(seconds: float) -> None:
                if self._calibration_cancel.wait(max(0.0, seconds)):
                    raise _CalibrationCancelled

            try:
                outcome = calibrate_channel(channel, sleep_fn)
            except _CalibrationCancelled:
                return
            except Exception as exc:  # noqa: BLE001
                outcome = CalibrationSendOutcome(0, False, str(exc), None)
            if not self._calibration_cancel.is_set():
                self.calibration_done_signal.emit(outcome, channel_kind, helper_key)

        thread = threading.Thread(target=worker, name="calibration", daemon=True)
        self._calibration_thread = thread
        thread.start()

    def _finish_calibration_failure(
        self,
        channel_kind: ChannelKind,
        helper_key: str,
        error: str,
    ) -> None:
        # 发送样本失败或通道不可用时，明确标记该通道未通过校准。
        key = calibration_key(channel_kind, helper_key)
        self._settings.set_calibration(
            key,
            passed=False,
            app_version=self._app_version,
            note=error,
        )
        self._calibration_in_progress = False
        self._calibration_request = None
        self._calibration_thread = None
        self._refresh_calibration_status()
        label = channel_display_name(channel_kind, helper_key)
        self.status_label.setText(f"校准失败：{label} — {error}")
        self._refresh_controls()
        QMessageBox.warning(
            self,
            "校准失败",
            f"未能完成 {label} 的校准：{error}\n该通道当前不可用于任务。",
        )

    def _on_calibration_done(
        self,
        outcome: CalibrationSendOutcome,
        channel_kind: ChannelKind,
        helper_key: str,
    ) -> None:
        # 样本已发送并等待 2 秒：要求用户核对 Tappo 累计数后再写入校准结果。
        if self._shutting_down:
            return
        if not self._calibration_in_progress:
            return
        if not outcome.ok:
            self._finish_calibration_failure(
                channel_kind,
                helper_key,
                outcome.error or "发送校准样本失败",
            )
            return
        label = channel_display_name(channel_kind, helper_key)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("核对校准结果")
        box.setText(f"Tappo 设置页的累计点击数是否恰好增加了 {CALIBRATION_COUNT}？")
        box.setInformativeText(
            "请以 Tappo 实际显示为准。\n"
            "没有增加、增加不足或无法判断时，请选择“否”。"
        )
        yes = box.addButton("是，增加了 10", QMessageBox.ButtonRole.YesRole)
        box.addButton("否", QMessageBox.ButtonRole.NoRole)
        box.exec()
        passed = box.clickedButton() is yes
        # 校准结果按通道/辅助键和工具版本保存，切换通道不会互相覆盖。
        key = calibration_key(channel_kind, helper_key)
        self._settings.set_calibration(
            key,
            passed=passed,
            app_version=self._app_version,
            note="" if passed else "用户核对未通过",
        )
        self._calibration_in_progress = False
        self._calibration_request = None
        self._calibration_thread = None
        self._refresh_calibration_status()
        if passed:
            self.status_label.setText(f"校准通过：{label}。现在可以使用该通道开始任务。")
        else:
            self.status_label.setText(
                f"校准未通过：{label} 当前版本不支持或未计入，不能用于任务。"
            )
        self._refresh_controls()

    # ------------------------------------------------------------- events / hooks
    def attach_session_monitor(self, monitor: SessionMonitorLike) -> None:
        # 窗口不直接创建平台监听器，由 app.py 组装后注入。
        self._session_monitor = monitor

    def on_session_interrupt(self, reason: str) -> None:
        """由会话监听线程调用；只设置控制器暂停请求，不直接改界面。"""
        # 锁屏、会话断开和显示变化都映射为暂停原因，等待用户手动继续。
        controller = self._controller
        if controller is None:
            return
        mapping = {
            "session_locked": StopReason.SESSION_LOCKED.value,
            "session_disconnected": StopReason.SESSION_DISCONNECTED.value,
            "display_changed": StopReason.DISPLAY_CHANGED.value,
        }
        stop_reason = mapping.get(reason, StopReason.SESSION_LOCKED.value)
        if controller.status in (TaskStatus.COUNTDOWN, TaskStatus.RUNNING):
            controller.pause(stop_reason, describe_reason(stop_reason))

    def _on_emergency_hotkey(self) -> None:
        # 热键回调可能在热键线程执行；控制器方法本身是线程安全的。
        controller = self._controller
        if controller is not None and controller.status.is_active:
            controller.emergency_stop()

    def changeEvent(self, event: QEvent) -> None:
        # 鼠标垫模式依赖窗口可见，最小化时立即自动暂停；辅助键模式保持运行。
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            controller = self._controller
            if (
                controller is not None
                and controller.status in (TaskStatus.COUNTDOWN, TaskStatus.RUNNING)
                and controller.spec.channel is ChannelKind.MOUSE_PAD
            ):
                controller.pause(
                    StopReason.WINDOW_MINIMIZED.value,
                    "窗口已最小化，已自动暂停",
                )

    def closeEvent(self, event: Any) -> None:
        # 关闭窗口前先走统一的退出清理，再接受关闭事件。
        self.shutdown()
        event.accept()

    def shutdown(self) -> None:
        # 退出统一收尾：取消校准、暂停并保存任务、注销热键、停止监听、隐藏托盘。
        if self._shutting_down:
            return
        self._preferences_timer.stop()
        self._persist_form_preferences()
        self._shutting_down = True
        self._calibration_timer.stop()
        self._calibration_cancel.set()
        controller = self._controller
        if controller is not None:
            if controller.status in (TaskStatus.COUNTDOWN, TaskStatus.RUNNING):
                controller.pause(StopReason.APP_EXIT.value, "退出程序，任务已暂停")
            controller.join(3.0)
        self._hotkey.stop()
        if self._session_monitor is not None:
            self._session_monitor.stop()
        if self._tray is not None:
            self._tray.hide()
        calibration_thread = self._calibration_thread
        if calibration_thread is not None and calibration_thread.is_alive():
            calibration_thread.join(timeout=2.0)
