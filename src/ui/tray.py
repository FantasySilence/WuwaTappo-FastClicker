# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 系统托盘图标、提示与手动控制入口     #
# =============================================== #

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from domain import TaskStatus


class TrayIcon(QSystemTrayIcon):
    """托盘图标；只发出用户意图信号，不直接操作控制器或数据库。"""

    # 菜单和图标点击映射为异步信号，交给主窗口统一处理。
    show_requested = Signal()
    pause_requested = Signal()
    resume_requested = Signal()
    stop_requested = Signal()
    quit_requested = Signal()

    def __init__(self, icon: QIcon, parent: QWidget | None = None) -> None:
        super().__init__(icon, parent)
        self.setObjectName("TrayIcon")
        # 菜单项按任务状态动态启用/禁用，初始状态为 idle。
        self._menu = QMenu(parent)
        self._show_action = self._menu.addAction("显示主窗口")
        self._show_action.triggered.connect(self._emit_show)
        self._menu.addSeparator()
        self._pause_action = self._menu.addAction("暂停")
        self._pause_action.triggered.connect(self.pause_requested.emit)
        self._resume_action = self._menu.addAction("继续")
        self._resume_action.triggered.connect(self.resume_requested.emit)
        self._stop_action = self._menu.addAction("停止")
        self._stop_action.triggered.connect(self.stop_requested.emit)
        self._menu.addSeparator()
        self._quit_action = self._menu.addAction("退出")
        self._quit_action.triggered.connect(self.quit_requested.emit)
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)
        self.update_actions(TaskStatus.IDLE)

    def _emit_show(self) -> None:
        self.show_requested.emit()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        # 单击或双击托盘图标都恢复主窗口。
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_requested.emit()

    def update_actions(self, status: TaskStatus) -> None:
        # 暂停仅对运行/倒计时有效，继续仅对暂停有效，停止对活跃任务有效。
        running = status in (TaskStatus.COUNTDOWN, TaskStatus.RUNNING)
        paused = status is TaskStatus.PAUSED
        active = status.is_active
        self._pause_action.setEnabled(running)
        self._resume_action.setEnabled(paused)
        self._stop_action.setEnabled(active)

    def set_tooltip(self, text: str) -> None:
        # 最小化到托盘时，提示文字要表明任务仍在运行或已暂停。
        self.setToolTip(text)
