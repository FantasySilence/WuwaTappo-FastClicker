# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：默认 onedir，不生成单文件临时解包程序。"""

from pathlib import Path

root = Path(SPECPATH).resolve().parent
src = root / "src"
resources = root / "resources"

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(src)],
    binaries=[],
    datas=[(str(resources), "resources")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)


def _filter_polluted_binaries(binaries):
    """排除从系统 PATH（例如 Anaconda）误收集的旧 ICU/UCRT 运行库。

    Qt6Core 在 Windows 上使用系统 ICU；把旧版 icuuc/icudt 打进包会覆盖系统版本，
    导致 import PySide6.QtGui 时出现“找不到指定的程序”的加载错误。
    """
    filtered = []
    for entry in binaries:
        destination = Path(entry[0])
        source = str(entry[1]).lower().replace("/", "\\")
        name = destination.name.lower()
        if name.startswith("icu") or name == "ucrtbase.dll":
            continue
        if any(marker in source for marker in ("anaconda", "anoconda", "miniconda")):
            continue
        filtered.append(entry)
    return filtered


a.binaries = _filter_polluted_binaries(a.binaries)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="wuwa-tappo-supplement",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(resources / "app.ico"),
    version=str(root / "tools" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="wuwa-tappo-supplement",
)
