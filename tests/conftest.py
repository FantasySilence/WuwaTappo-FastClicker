# =================================================== #
# @Author: Fantasy_Silence                            #
# @Time: 2026-12-22                                   #
# @IDE: Visual Studio Code & PyCharm                  #
# @Python: 3.12.7                                     #
# =================================================== #
# @Description: pytest 共用配置：导入路径与离屏 Qt 环境 #
# =================================================== #

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
TESTS = ROOT / "tests"
# 让测试既能导入 src/ 下的业务模块，也能导入 tests/fakes.py。
for entry in (str(SRC), str(TESTS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

# 界面测试不需要真实桌面，默认使用离屏 Qt 平台。
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
