# =============================================== #
# @Author: Fantasy_Silence                        #
# @Time: 2026-12-22                               #
# @IDE: Visual Studio Code & PyCharm              #
# @Python: 3.12.7                                 #
# =============================================== #
# @Description: 无业务功能的点击垫窗口区域          #
# =============================================== #

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget


class ClickPad(QWidget):
    """只负责绘制和接收系统点击的静态区域，不绑定任何业务动作。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ClickPad")
        # 需要真实 HWND，Win32 WindowFromPoint 才能确认点击落点属于垫子。
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setMinimumSize(260, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._hwnd = int(self.winId())

    def native_hwnd(self) -> int:
        """返回原生窗口句柄，供窗口探测与鼠标守卫使用。"""
        # 构造时已经强制创建原生窗口，这里直接返回缓存句柄。
        return self._hwnd

    def paintEvent(self, event: object) -> None:  # noqa: ARG002
        # 自行绘制背景、靶心和说明文字，避免子控件抢占点击命中。
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        painter.setPen(QPen(QColor("#6366f1"), 2, Qt.PenStyle.DashLine))
        painter.setBrush(QColor("#eef2ff"))
        painter.drawRoundedRect(rect, 18, 18)

        # 靶心图案只用于视觉提示，不参与任何点击判断。
        center_x = rect.center().x()
        center_y = rect.center().y()
        painter.setPen(QPen(QColor("#6366f1"), 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(center_x - 34, center_y - 78, 68, 68))
        painter.drawLine(int(center_x - 44), int(center_y - 44), int(center_x + 44), int(center_y - 44))
        painter.drawLine(int(center_x), int(center_y - 88), int(center_x), int(center_y))

        # 文字绘制在垫子内部，整个区域仍然是同一个可点击窗口。
        title_font = QFont("Microsoft YaHei UI", 16)
        title_font.setWeight(QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(QColor("#3730a3"))
        painter.drawText(
            QRectF(rect.left(), center_y - 2, rect.width(), 30),
            int(Qt.AlignmentFlag.AlignCenter),
            "点击垫",
        )

        hint_font = QFont("Microsoft YaHei UI", 9)
        painter.setFont(hint_font)
        painter.setPen(QColor("#6366f1"))
        painter.drawText(
            QRectF(rect.left() + 12, center_y + 30, rect.width() - 24, 44),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
            "鼠标垫通道只向这里发送左键\n运行期间请把指针留在垫内",
        )
        painter.end()
