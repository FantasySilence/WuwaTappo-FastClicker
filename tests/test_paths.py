# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 项目 .temp 数据目录优先与回退逻辑测试 #
# =============================================== #

from __future__ import annotations

from pathlib import Path

import pytest

from storage import paths


@pytest.fixture(autouse=True)
def clear_data_dir_cache():
    # lru_cache 会记住首次解析结果，测试前后都要清空，避免用例互相影响。
    paths._resolve_data_dir.cache_clear()
    yield
    paths._resolve_data_dir.cache_clear()


def test_data_dir_prefers_project_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 项目根目录下没有 .temp 时，应自动创建并使用它保存任务数据。
    monkeypatch.setattr(paths, "_project_root", lambda: tmp_path)
    assert not (tmp_path / ".temp").exists()

    data_dir = paths.data_dir()

    assert data_dir == tmp_path / ".temp"
    assert data_dir.is_dir()
    assert paths.settings_path().parent == data_dir
    assert paths.tasks_db_path().parent == data_dir
    assert paths.logs_dir().parent == data_dir


def test_data_dir_falls_back_when_project_temp_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 项目根目录下的 .temp 是文件而不是目录时无法保存，应回退到 LOCALAPPDATA。
    project_root = tmp_path / "project"
    project_root.mkdir()
    (project_root / ".temp").write_text("not a directory", encoding="utf-8")
    local_app_data = tmp_path / "localappdata"
    monkeypatch.setattr(paths, "_project_root", lambda: project_root)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))

    data_dir = paths.data_dir()

    assert data_dir == local_app_data / paths.DATA_DIR_NAME
    assert data_dir.is_dir()


def test_frozen_project_root_is_exe_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # PyInstaller 打包后 sys.frozen 为真，数据目录应跟随 exe 所在目录。
    exe = tmp_path / "wuwa-tappo-supplement.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(paths.sys, "executable", str(exe))

    assert paths._project_root() == tmp_path
