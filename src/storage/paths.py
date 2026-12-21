# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 本机数据目录与文件路径定义          #
# =============================================== #

from __future__ import annotations

import os
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

DATA_DIR_NAME = "WuwaTappoSupplement"
TEMP_DIR_NAME = ".temp"


def _project_root() -> Path:
    # 打包后以 exe 所在目录作为根，让 .temp 数据目录和 exe 保持在同一目录。
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # 源码布局下 paths.py 位于 <项目根>/src/storage/paths.py，向上三级即项目根目录。
    return Path(__file__).resolve().parents[2]


def _fallback_data_dir() -> Path:
    # 项目根目录不可写（例如打包程序安装在受保护目录）时回退到用户数据目录。
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / DATA_DIR_NAME


def _is_writable(path: Path) -> bool:
    # 写入临时探针文件确认目录真的可写，Windows 下 ACL 限制用 os.access 不一定可靠。
    try:
        with tempfile.NamedTemporaryFile(dir=path, prefix=".write-probe-", delete=True):
            pass
        return True
    except OSError:
        return False


@lru_cache(maxsize=1)
def _resolve_data_dir() -> Path:
    project_temp = _project_root() / TEMP_DIR_NAME
    try:
        # 优先使用项目根目录下的 .temp；不存在就创建。
        project_temp.mkdir(parents=True, exist_ok=True)
        if _is_writable(project_temp):
            return project_temp
    except OSError:
        pass
    fallback = _fallback_data_dir()
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def data_dir() -> Path:
    # 返回已确认可写的数据目录；目录在运行中被删除时重新创建。
    path = _resolve_data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_data_dir() -> Path:
    # 启动和写日志前确保数据目录存在。
    return data_dir()


def settings_path() -> Path:
    # 设置和通道校准记录都保存在这个 JSON 文件中。
    return data_dir() / "settings.json"


def tasks_db_path() -> Path:
    # SQLite 任务账本：任务、预留额度、恢复和每日统计。
    return data_dir() / "tasks.db"


def logs_dir() -> Path:
    # 日志目录与文件分开，便于备份、卸载和排查。
    return data_dir() / "logs"


def log_path() -> Path:
    return logs_dir() / "app.log"
