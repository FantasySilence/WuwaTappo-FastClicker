# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 手动验证真实 SendInput 的隔离小工具 #
# =============================================== #

"""手动验证真实 SendInput 的隔离小工具。

用法示例：
    .venv\\Scripts\\python.exe tools\\smoke_win32.py --mode mouse --count 10 --interval 0.1
    .venv\\Scripts\\python.exe tools\\smoke_win32.py --mode key --key F24 --count 10 --interval 0.1

运行前请先记下 Tappo 设置页的累计点击数。工具发送完成后会等待 2 秒，
再请人工核对累计数是否按预期增加。该脚本不读取 Tappo 的任何数据。
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
# 独立运行时也把 src/ 加入导入路径，便于直接调用平台输入层。
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from channels.helper_key import resolve_helper_key  # noqa: E402
from platform_win import input_send  # noqa: E402


def parse_args() -> argparse.Namespace:
    # 支持鼠标和辅助键两种人工校验模式，参数含义与界面校准保持一致。
    parser = argparse.ArgumentParser(description="手动验证 SendInput 的隔离小工具")
    parser.add_argument("--mode", choices=("mouse", "key"), required=True)
    parser.add_argument("--key", default="F24", help="辅助键名，例如 F24")
    parser.add_argument("--count", type=int, default=10, help="发送次数")
    parser.add_argument("--interval", type=float, default=0.1, help="间隔秒数")
    parser.add_argument("--wait", type=float, default=2.0, help="发送后等待秒数")
    return parser.parse_args()


def main() -> int:
    # 先校验参数并打印 INPUT 结构体大小，再等待用户确认和 3 秒倒计时。
    args = parse_args()
    if args.count <= 0 or args.interval < 0 or args.wait < 0:
        print("参数无效：count 必须为正，interval/wait 不能为负。")
        return 2
    print(f"INPUT 结构体大小：{ctypes.sizeof(input_send.INPUT)} 字节（64 位应为 40）")
    if args.mode == "mouse":
        print(f"将以当前指针位置为落点发送 {args.count} 次鼠标左键，请先确认落点安全。")
    else:
        vk = resolve_helper_key(args.key)
        if vk is None:
            print(f"不支持的辅助键：{args.key}")
            return 2
        print(f"将发送 {args.count} 次 {args.key}（虚拟键码 0x{vk:02X}）。")
    print("请先记下 Tappo 当前累计点击数。按回车后倒计时 3 秒开始；Ctrl+C 可中止。")
    try:
        input()
    except EOFError:
        print("未检测到交互输入，已取消。")
        return 2
    for remaining in (3, 2, 1):
        print(f"{remaining}...", flush=True)
        time.sleep(1.0)

    sent = 0
    for index in range(args.count):
        # 鼠标模式使用当前指针位置；辅助键模式每次发送完整的按下与抬起。
        if args.mode == "mouse":
            result = input_send.send_left_click()
        else:
            assert vk is not None
            result = input_send.send_key_press(vk)
        if not result.ok:
            print(f"第 {index + 1} 次发送失败：{result.error}")
            return 1
        sent += 1
        if index < args.count - 1:
            time.sleep(args.interval)
    print(f"已发送 {sent} 次，等待 {args.wait:g} 秒后请核对 Tappo 累计数。")
    time.sleep(args.wait)
    print("完成。累计数是否增加由人工核对，脚本不会读取 Tappo。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已中止。")
        raise SystemExit(130) from None
