# ======================================================= #
# @Author: Fantasy_Silence                                #
# @Time: 2026-12-22                                       #
# @IDE: Visual Studio Code & PyCharm                      #
# @Python: 3.12.7                                         #
# ======================================================= #
# @Description: 程序入口：把 src/ 加进模块搜索路径后启动应用 #
# ======================================================= #

from __future__ import annotations

import sys
from pathlib import Path


def _boot() -> int:
    # 源码直接放在 src/ 下，不经过包目录，这里先补齐模块搜索路径。
    root = Path(__file__).resolve().parent
    src = root / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

    # 延迟导入 app，确保其内部模块都能找到 src/ 下的文件。
    from app import main

    return main()


# 只有直接执行本文件时才启动应用，被导入时不产生副作用。
if __name__ == "__main__":
    raise SystemExit(_boot())
