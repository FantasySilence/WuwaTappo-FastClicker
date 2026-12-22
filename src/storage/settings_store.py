# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 设置的原子读写与通道校准记录         #
# =============================================== #

from __future__ import annotations

import copy
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from domain import (
    DEFAULT_HELPER_KEY,
    DEFAULT_INTERVAL_MS,
    DEFAULT_TOTAL_COUNT,
    ChannelKind,
)

DEFAULT_TASK_PREFERENCES: dict[str, Any] = {
    "total_count": DEFAULT_TOTAL_COUNT,
    "interval_ms": DEFAULT_INTERVAL_MS,
    "channel": ChannelKind.MOUSE_PAD.value,
    "helper_key": DEFAULT_HELPER_KEY,
}

DEFAULT_SETTINGS: dict[str, Any] = {
    # 默认急停热键刻意避开 Tappo 常用的 F7/F8/F9。
    "hotkey": "Ctrl+Alt+X",
    "calibrations": {},
    "task_preferences": copy.deepcopy(DEFAULT_TASK_PREFERENCES),
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> dict[str, Any]:
        # 文件损坏或不存在时回退到默认设置，不阻止程序启动。
        data: dict[str, Any] = {}
        try:
            raw = self._path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
        except (OSError, json.JSONDecodeError, ValueError):
            data = {}
        merged = copy.deepcopy(DEFAULT_SETTINGS)
        # 保留旧版本中没有的新默认字段；calibrations 必须是字典。
        merged.update(data)
        if not isinstance(merged.get("calibrations"), dict):
            merged["calibrations"] = {}
        if not isinstance(merged.get("task_preferences"), dict):
            merged["task_preferences"] = copy.deepcopy(DEFAULT_TASK_PREFERENCES)
        return merged

    def save(self, data: dict[str, Any]) -> None:
        # 先写同目录临时文件并 fsync，再用 os.replace 原子替换。
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._path.parent),
            prefix=f"{self._path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def get_hotkey(self) -> str:
        # 空值或非字符串一律回退到默认热键。
        value = self.load().get("hotkey")
        if isinstance(value, str) and value.strip():
            return value.strip()
        return str(DEFAULT_SETTINGS["hotkey"])

    def set_hotkey(self, hotkey: str) -> None:
        data = self.load()
        data["hotkey"] = hotkey.strip()
        self.save(data)

    def get_task_preferences(self) -> dict[str, Any]:
        # 以默认参数为底，把上次保存的表单选择合并进来；缺失字段不会导致启动失败。
        preferences = copy.deepcopy(DEFAULT_TASK_PREFERENCES)
        stored = self.load().get("task_preferences")
        if isinstance(stored, dict):
            for key in preferences:
                if key in stored:
                    preferences[key] = stored[key]
        return preferences

    def set_task_preferences(
        self,
        *,
        total_count: int,
        interval_ms: int,
        channel: str,
        helper_key: str,
    ) -> None:
        # 保存用户上次在任务表单中选择的次数、间隔、通道和辅助键。
        data = self.load()
        data["task_preferences"] = {
            "total_count": int(total_count),
            "interval_ms": int(interval_ms),
            "channel": str(channel),
            "helper_key": str(helper_key).strip().upper(),
        }
        self.save(data)

    def get_calibration(self, key: str, app_version: str) -> dict[str, Any] | None:
        # 只有通过、且工具版本一致的校准记录才算有效。
        data = self.load()
        record = data.get("calibrations", {}).get(key)
        if not isinstance(record, dict):
            return None
        if record.get("passed") is not True:
            return None
        if record.get("tool_version") != app_version:
            return None
        return dict(record)

    def is_calibrated(self, key: str, app_version: str) -> bool:
        return self.get_calibration(key, app_version) is not None

    def set_calibration(
        self,
        key: str,
        *,
        passed: bool,
        app_version: str,
        note: str = "",
    ) -> dict[str, Any]:
        # 每次校准结果都写入时间戳和工具版本，Tappo 更新后需人工重新校准。
        data = self.load()
        calibrations = data.setdefault("calibrations", {})
        record: dict[str, Any] = {
            "passed": bool(passed),
            "calibrated_at": _now_iso(),
            "tool_version": app_version,
        }
        if note:
            record["note"] = note
        calibrations[key] = record
        self.save(data)
        return record

    def clear_calibration(self, key: str) -> None:
        # 只清除指定通道/辅助键的校准记录。
        data = self.load()
        calibrations = data.setdefault("calibrations", {})
        if key in calibrations:
            del calibrations[key]
            self.save(data)

    def clear_all_calibrations(self) -> None:
        data = self.load()
        data["calibrations"] = {}
        self.save(data)
