# ==================================================== #
# @Author: Fantasy_Silence                             #
# @Time: 2026-12-22                                    #
# @IDE: Visual Studio Code & PyCharm                   #
# @Python: 3.12.7                                      #
# ==================================================== #
# @Description: Win32 SendInput 与 64 位 INPUT 结构封装 #
# ==================================================== #

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from channels.base import SendResult
from domain import StopReason

if sys.platform != "win32":
    raise ImportError("input_send 仅支持 Windows")

# 使用 use_last_error 保存 Win32 错误码，SendInput 失败时可以给出原因。
_user32 = ctypes.WinDLL("user32", use_last_error=True)

# 64 位 Windows 上指针宽度为 8 字节；INPUT 联合体的对齐必须和 Win32 一致。
ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

KEYEVENTF_KEYUP = 0x0002


class MOUSEINPUT(ctypes.Structure):
    # 与 Win32 MOUSEINPUT 对齐，dx/dy 固定为 0，表示使用系统当前指针位置。
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    # 与 Win32 KEYBDINPUT 对齐；发送辅助键时只填 wVk 和 dwFlags。
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class INPUT_UNION(ctypes.Union):
    # Win32 INPUT 是 type + 联合体，64 位下整个结构体应为 40 字节。
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    # 匿名联合体让 input.mi / input.ki 可以直接访问。
    _anonymous_ = ("union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", INPUT_UNION),
    ]


_user32.SendInput.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(INPUT),
    ctypes.c_int,
]
_user32.SendInput.restype = wintypes.UINT


def _send(inputs: tuple[INPUT, ...]) -> SendResult:
    # 所有模拟输入都从这里进入 SendInput，业务代码不直接碰 Win32。
    if not inputs:
        return SendResult.failure("没有可发送的输入事件", StopReason.SEND_FAILED.value)
    array = (INPUT * len(inputs))(*inputs)
    ctypes.set_last_error(0)
    sent = int(_user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT)))
    if sent != len(inputs):
        error = ctypes.get_last_error()
        if 0 < sent < len(inputs):
            # 极端情况下只接受了一部分事件（例如按下已插入、抬起被拦截），
            # 立即补发对应的抬起，避免留下按住的键或鼠标按钮。
            try:
                releases = _rescue_inputs(inputs, sent)
                if releases:
                    release_array = (INPUT * len(releases))(*releases)
                    _user32.SendInput(len(releases), release_array, ctypes.sizeof(INPUT))
            except Exception:
                pass
        return SendResult.failure(
            f"SendInput 只接受了 {sent}/{len(inputs)} 个事件（错误码 {error}）",
            StopReason.SEND_FAILED.value,
        )
    return SendResult.success()


def _rescue_inputs(inputs: tuple[INPUT, ...], accepted: int) -> list[INPUT]:
    # 计算部分被接受事件对应的“抬起”事件，用于避免按键/鼠标被卡住。
    releases: list[INPUT] = []
    for item in inputs[:accepted]:
        if item.type == INPUT_MOUSE:
            if item.mi.dwFlags & MOUSEEVENTF_LEFTDOWN:
                releases.append(_mouse_input(MOUSEEVENTF_LEFTUP))
        elif item.type == INPUT_KEYBOARD:
            if not (item.ki.dwFlags & KEYEVENTF_KEYUP):
                releases.append(_keyboard_input(item.ki.wVk, KEYEVENTF_KEYUP))
    return releases


def _mouse_input(flags: int) -> INPUT:
    # 鼠标事件不移动指针，只指定左键按下或抬起标志。
    return INPUT(
        type=INPUT_MOUSE,
        union=INPUT_UNION(
            mi=MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=0,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def _keyboard_input(vk: int, flags: int) -> INPUT:
    # 键盘事件不设置扫描码标志，直接按虚拟键码发送。
    return INPUT(
        type=INPUT_KEYBOARD,
        union=INPUT_UNION(
            ki=KEYBDINPUT(
                wVk=vk,
                wScan=0,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def send_left_click() -> SendResult:
    """发送一次完整的鼠标左键按下与抬起，使用系统当前指针位置。"""
    # 按下和抬起放在同一次 SendInput 调用中，尽量保证动作成对完成。
    return _send((_mouse_input(MOUSEEVENTF_LEFTDOWN), _mouse_input(MOUSEEVENTF_LEFTUP)))


def send_key_press(vk: int) -> SendResult:
    """发送一次完整的辅助键按下与抬起，不附加任何修饰键。"""
    # 虚拟键码必须落在合法字节范围内，非法值直接返回失败。
    if not (0 < int(vk) <= 0xFF):
        return SendResult.failure("虚拟键码无效", StopReason.HELPER_KEY_UNSUPPORTED.value)
    return _send(
        (
            _keyboard_input(int(vk), 0),
            _keyboard_input(int(vk), KEYEVENTF_KEYUP),
        )
    )
