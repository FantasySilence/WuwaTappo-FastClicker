# ========================================================= #
# @Author: Fantasy_Silence                                  #
# @Time: 2026-12-22                                         #
# @IDE: Visual Studio Code & PyCharm                        #
# @Python: 3.12.7                                           #
# ========================================================= #
# @Description: 任务参数表单：次数、间隔/频率双向换算与通道选择 #
# ========================================================= #

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from channels.helper_key import HELPER_KEY_NAMES
from domain import (
    DEFAULT_HELPER_KEY,
    DEFAULT_INTERVAL_MS,
    DEFAULT_TOTAL_COUNT,
    MAX_INTERVAL_MS,
    MAX_TOTAL_COUNT,
    MIN_INTERVAL_MS,
    MIN_TOTAL_COUNT,
    ChannelKind,
    TaskSpec,
    frequency_from_interval_ms,
    interval_ms_from_frequency,
)
from ui.formatting import format_duration_ms


class FrequencySpinBox(QDoubleSpinBox):
    """频率输入框：内部使用 9 位小数，显示时去掉多余的 0。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setDecimals(9)
        self.setRange(
            1000.0 / MAX_INTERVAL_MS,
            1000.0 / MIN_INTERVAL_MS,
        )
        self.setSingleStep(0.1)
        self.setSuffix(" 次/秒")
        # 编辑完成后再触发换算，避免用户输入“0.2”过程中的半成品被当成值。
        self.setKeyboardTracking(False)

    def textFromValue(self, value: float) -> str:
        # Qt 会自动追加速度单位后缀，这里只返回数字部分。
        text = f"{value:.9f}".rstrip("0").rstrip(".")
        return text or "0"

    def valueFromText(self, text: str) -> float:
        # 兼容带单位或不带单位的粘贴文本，非法输入时保留原值。
        cleaned = text.replace("次/秒", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return self.value()


class TaskForm(QWidget):
    """任务参数表单；所有参数最终都转换为 TaskSpec 再交给控制器。"""

    # 任意参数变化时发出，主窗口据此刷新校准状态、预计耗时和按钮状态。
    specChanged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing = False
        self._editable = True

        self.total_spin = QSpinBox(self)
        # 总次数只允许正整数，范围由 domain 中的常量统一约束。
        self.total_spin.setRange(MIN_TOTAL_COUNT, MAX_TOTAL_COUNT)
        self.total_spin.setValue(DEFAULT_TOTAL_COUNT)
        self.total_spin.setGroupSeparatorShown(True)
        self.total_spin.setSuffix(" 次")
        self.total_spin.setToolTip(
            f"允许范围：{MIN_TOTAL_COUNT:,}～{MAX_TOTAL_COUNT:,} 次"
        )

        self.interval_spin = QDoubleSpinBox(self)
        # 界面显示秒，内部始终按毫秒整数参与校验与保存。
        self.interval_spin.setDecimals(3)
        self.interval_spin.setRange(MIN_INTERVAL_MS / 1000.0, MAX_INTERVAL_MS / 1000.0)
        self.interval_spin.setSingleStep(0.01)
        self.interval_spin.setValue(DEFAULT_INTERVAL_MS / 1000.0)
        self.interval_spin.setSuffix(" 秒")
        self.interval_spin.setToolTip(
            f"允许范围：{MIN_INTERVAL_MS / 1000:g}～{MAX_INTERVAL_MS / 1000:g} 秒，"
            "内部按整数毫秒保存"
        )

        self.frequency_spin = FrequencySpinBox(self)
        self.frequency_spin.setToolTip("与点击间隔双向换算；例如 5 次/秒对应 0.2 秒")
        # 初始化时保证频率与默认间隔一致。
        self.frequency_spin.setValue(frequency_from_interval_ms(self.interval_ms()))

        self.channel_combo = QComboBox(self)
        # userData 保存 ChannelKind 的字符串值，读取时再转换回枚举。
        self.channel_combo.addItem("鼠标垫", ChannelKind.MOUSE_PAD.value)
        self.channel_combo.addItem("辅助键", ChannelKind.HELPER_KEY.value)

        self.helper_key_combo = QComboBox(self)
        self.helper_key_combo.addItems(HELPER_KEY_NAMES)
        self.helper_key_combo.setCurrentText(DEFAULT_HELPER_KEY)

        self.preview_label = QLabel(self)
        self.preview_label.setObjectName("PreviewLabel")

        self.range_hint = QLabel(
            (
                f"总次数 {MIN_TOTAL_COUNT:,}～{MAX_TOTAL_COUNT:,}；"
                f"间隔 {MIN_INTERVAL_MS / 1000:g}～{MAX_INTERVAL_MS / 1000:g} 秒；"
                "内部按整数毫秒保存。"
            ),
            self,
        )
        self.range_hint.setObjectName("RangeHint")
        self.range_hint.setWordWrap(True)

        form = QFormLayout()
        # 标签右对齐，输入框左对齐；垂直间距与整体视觉保持一致。
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        form.addRow("总次数", self.total_spin)
        form.addRow("点击间隔", self.interval_spin)
        form.addRow("等效频率", self.frequency_spin)
        # 发送通道与辅助键各占一行，保持和其他表单项一致的垂直间距。
        form.addRow("发送通道", self.channel_combo)
        form.addRow("辅助键", self.helper_key_combo)
        form.addRow("预计耗时", self.preview_label)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(form)
        layout.addWidget(self.range_hint)

        self.interval_spin.valueChanged.connect(self._on_interval_changed)
        self.frequency_spin.valueChanged.connect(self._on_frequency_changed)
        self.total_spin.valueChanged.connect(self._on_param_changed)
        self.channel_combo.currentIndexChanged.connect(self._on_channel_changed)
        self.helper_key_combo.currentIndexChanged.connect(self._on_param_changed)

        self._update_preview()
        self._update_helper_key_enabled()

    def interval_ms(self) -> int:
        # 秒值转回整数毫秒；SpinBox 的 3 位小数正好对应毫秒精度。
        return int(round(self.interval_spin.value() * 1000.0))

    def current_channel(self) -> ChannelKind:
        # 把下拉框的字符串数据还原为强类型枚举。
        return ChannelKind(str(self.channel_combo.currentData()))

    def helper_key(self) -> str:
        # 统一去掉空白并转大写，避免同一按键出现不同写法。
        return self.helper_key_combo.currentText().strip().upper()

    def spec(self) -> TaskSpec:
        # 构造 TaskSpec 时会再次执行范围校验，非法参数抛出 ValueError。
        return TaskSpec(
            total_count=int(self.total_spin.value()),
            interval_ms=self.interval_ms(),
            channel=self.current_channel(),
            helper_key=self.helper_key(),
        )

    def set_spec(self, spec: TaskSpec) -> None:
        # 程序化填充不会触发 specChanged；_syncing 同时阻止换算逻辑递归。
        self._syncing = True
        try:
            self.total_spin.setValue(spec.total_count)
            self.interval_spin.setValue(spec.interval_ms / 1000.0)
            self.frequency_spin.setValue(frequency_from_interval_ms(spec.interval_ms))
            index = self.channel_combo.findData(spec.channel.value)
            if index >= 0:
                self.channel_combo.setCurrentIndex(index)
            helper_index = self.helper_key_combo.findText(spec.helper_key)
            if helper_index < 0:
                self.helper_key_combo.addItem(spec.helper_key)
                helper_index = self.helper_key_combo.findText(spec.helper_key)
            self.helper_key_combo.setCurrentIndex(helper_index)
        finally:
            self._syncing = False
        self._update_helper_key_enabled()
        self._update_preview()

    def set_editable(self, editable: bool) -> None:
        # 任务运行、暂停或倒计时期间，全部参数只读。
        self._editable = editable
        self.total_spin.setEnabled(editable)
        self.interval_spin.setEnabled(editable)
        self.frequency_spin.setEnabled(editable)
        self.channel_combo.setEnabled(editable)
        self._update_helper_key_enabled()

    def _update_helper_key_enabled(self) -> None:
        # 只有选择辅助键通道且当前可编辑时，才允许选择具体辅助键。
        self.helper_key_combo.setEnabled(
            self._editable and self.current_channel() is ChannelKind.HELPER_KEY
        )

    def _on_interval_changed(self, value: float) -> None:
        # 用户修改间隔：限制到合法毫秒范围，再反向更新频率显示。
        if self._syncing:
            return
        ms = max(MIN_INTERVAL_MS, min(MAX_INTERVAL_MS, int(round(value * 1000.0))))
        self._syncing = True
        try:
            self.frequency_spin.setValue(frequency_from_interval_ms(ms))
        finally:
            self._syncing = False
        self._update_preview()
        self.specChanged.emit()

    def _on_frequency_changed(self, value: float) -> None:
        # 用户修改频率：换算成毫秒后回填间隔；非法值恢复为原间隔对应频率。
        if self._syncing:
            return
        try:
            ms = interval_ms_from_frequency(value)
        except ValueError:
            known_ms = self.interval_ms()
            self._syncing = True
            try:
                self.frequency_spin.setValue(frequency_from_interval_ms(known_ms))
            finally:
                self._syncing = False
            return
        self._syncing = True
        try:
            self.interval_spin.setValue(ms / 1000.0)
        finally:
            self._syncing = False
        self._update_preview()
        self.specChanged.emit()

    def _on_channel_changed(self) -> None:
        # 切换通道会同时影响辅助键可用性和校准提示。
        self._update_helper_key_enabled()
        self._on_param_changed()

    def _on_param_changed(self) -> None:
        # 其他参数变化：刷新预计耗时并通知主窗口。
        if self._syncing:
            return
        self._update_preview()
        self.specChanged.emit()

    def _update_preview(self) -> None:
        # 预计耗时只做展示，计算失败时用破折号表示参数无效。
        try:
            spec = self.spec()
        except ValueError:
            self.preview_label.setText("—")
            return
        self.preview_label.setText(f"约 {format_duration_ms(spec.expected_duration_ms)}")
