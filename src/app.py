# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 应用组装：连接时钟、通道、存储、Win32 平台层与 Qt 界面 #
# =============================================== #

"""应用组装：连接时钟、通道、存储、Win32 平台层与 Qt 界面。"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from channels.base import Channel
from channels.helper_key import HelperKeyChannel
from channels.mouse_pad import MousePadChannel
from core.clock import SystemClock
from domain import APP_NAME, APP_VERSION, ChannelKind, StopReason
from platform_win import input_send, session_power
from platform_win.hotkey import GlobalHotkey
from platform_win.session_power import SessionMonitor
from platform_win.window_probe import Win32PadProbe
from storage.paths import ensure_data_dir, log_path, logs_dir, settings_path, tasks_db_path
from storage.settings_store import SettingsStore
from storage.task_store import TaskStore
from ui.main_window import MainWindow


def resource_path(name: str) -> Path:
    # 源码运行时资源在仓库根目录；PyInstaller 打包后从 _MEIPASS 下读取。
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "resources" / name


def _configure_logging() -> None:
    # 日志只写入本机数据目录，并限制单文件体积，避免长期运行无限增长。
    ensure_data_dir()
    logs_dir().mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_path(),
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def build_channel_provider(
    pad_hwnd_provider: Callable[[], int],
) -> Callable[[ChannelKind, str], Channel]:
    # 鼠标垫通道全局共用一个实例；辅助键按具体键名缓存，便于沿用各自校准结果。
    probe = Win32PadProbe(pad_hwnd_provider)
    mouse_pad = MousePadChannel(probe, input_send)
    helper_channels: dict[str, HelperKeyChannel] = {}

    def get_channel(channel: ChannelKind, helper_key: str) -> Channel:
        if channel is ChannelKind.MOUSE_PAD:
            return mouse_pad
        key = helper_key.strip().upper()
        existing = helper_channels.get(key)
        if existing is None:
            existing = HelperKeyChannel(key, input_send)
            helper_channels[key] = existing
        return existing

    return get_channel


def _session_probe() -> str | None:
    # 每次发送前探测当前输入桌面；锁屏或安全桌面下返回暂停原因。
    try:
        if session_power.is_locked():
            return StopReason.SESSION_LOCKED.value
    except Exception:
        return None
    return None


def main() -> int:
    # 先准备本机数据目录、日志和任务账本，再创建 Qt 应用。
    ensure_data_dir()
    _configure_logging()
    logging.getLogger(__name__).info("启动 %s %s", APP_NAME, APP_VERSION)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("WuwaTappoSupplement")
    app.setApplicationVersion(APP_VERSION)
    app.setFont(QFont("Microsoft YaHei UI", 10))

    # 图标缺失时仍允许运行，只是窗口和托盘使用默认图标。
    icon_file = resource_path("app.ico")
    icon = QIcon(str(icon_file)) if icon_file.exists() else QIcon()
    app.setWindowIcon(icon)

    settings = SettingsStore(settings_path())
    store = TaskStore(tasks_db_path())
    # 启动时把上次未收尾的任务恢复为暂停状态，绝不自动继续发送。
    store.recover_interrupted()
    clock = SystemClock()
    hotkey = GlobalHotkey()

    # 主窗口负责界面和控制器生命周期；平台服务通过参数注入，便于测试替换。
    window = MainWindow(
        store=store,
        settings=settings,
        clock=clock,
        hotkey=hotkey,
        channel_provider_builder=build_channel_provider,
        session_probe=_session_probe,
        sleep_guard_factory=session_power.SleepGuard,
        app_version=APP_VERSION,
        icon=icon,
    )
    monitor = SessionMonitor(window.on_session_interrupt)
    window.attach_session_monitor(monitor)
    monitor.start()
    window.show()
    # 退出前统一暂停并保存任务、注销热键、停止会话监听和卸载鼠标守卫。
    app.aboutToQuit.connect(window.shutdown)

    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
