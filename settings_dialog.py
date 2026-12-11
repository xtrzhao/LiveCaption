"""Settings dialog."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from audio import default_speaker_name, list_loopback_devices
from config import LANGUAGE_LABELS, MODEL_LABELS


STYLE = """
QDialog { background: #10131a; color: #eef1f6; }
QLabel { color: #d9dee8; font-size: 13px; }
QLabel#title { font-size: 20px; font-weight: 600; color: #ffffff; }
QLabel#subtitle { color: #8e97a8; font-size: 12px; }
QLabel#section { color: #6ee7c7; font-size: 11px; font-weight: 600; letter-spacing: 1px; }
QFrame#line { background: #252a35; max-height: 1px; }
QComboBox, QSpinBox {
    background: #1a1f29; color: #eef1f6; border: 1px solid #2d3442;
    border-radius: 7px; padding: 7px 9px; min-height: 20px;
}
QComboBox:hover, QSpinBox:hover { border-color: #3c4658; }
QComboBox QAbstractItemView {
    background: #1a1f29; color: #eef1f6; selection-background-color: #2a3442;
    border: 1px solid #2d3442; outline: 0;
}
QCheckBox { color: #d9dee8; font-size: 13px; spacing: 8px; }
QCheckBox::indicator { width: 17px; height: 17px; border-radius: 5px;
    border: 1px solid #3a4352; background: #171b23; }
QCheckBox::indicator:checked { background: #6ee7c7; border-color: #6ee7c7; }
QSlider::groove:horizontal { height: 4px; background: #2a303c; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #6ee7c7; border-radius: 2px; }
QSlider::handle:horizontal { width: 15px; height: 15px; margin: -6px 0;
    border-radius: 7px; background: #eafff9; }
QPushButton { background: #202633; color: #eef1f6; border: 1px solid #303848;
    border-radius: 8px; padding: 8px 16px; }
QPushButton:hover { background: #283040; }
QPushButton#primary { background: #6ee7c7; color: #07100d; border: none; font-weight: 600; }
QPushButton#primary:hover { background: #8df0d8; }
"""


def _slider_row(slider: QSlider, value_label: QLabel) -> QWidget:
    wrap = QWidget()
    layout = QHBoxLayout(wrap)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    layout.addWidget(slider, 1)
    value_label.setMinimumWidth(52)
    value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    value_label.setStyleSheet("color:#aab3c3; font-size:12px;")
    layout.addWidget(value_label, 0)
    return wrap


class SettingsDialog(QDialog):
    reset_position_requested = Signal()

    def __init__(self, config: dict, parent=None):
        super().__init__(parent)
        self.config = dict(config)
        self.setWindowTitle("LiveCaption 设置")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setStyleSheet(STYLE)
        self._build()
        self.adjustSize()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 18)
        root.setSpacing(12)

        title = QLabel("字幕设置")
        title.setObjectName("title")
        root.addWidget(title)
        subtitle = QLabel("离线识别电脑正在播放的声音 · 不翻译")
        subtitle.setObjectName("subtitle")
        root.addWidget(subtitle)
        root.addSpacing(4)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(12)

        section = QLabel("声音与识别")
        section.setObjectName("section")
        root.addWidget(section)

        self.audio_combo = QComboBox()
        self.audio_combo.addItem("自动 · 系统默认扬声器", "auto")
        try:
            devices = list_loopback_devices()
        except Exception:
            devices = []
        default = default_speaker_name()
        for index, device in enumerate(devices):
            label = device.name + (" · 当前默认" if device.name == default else "")
            self.audio_combo.addItem(label, device.id)
        current_audio = self.config.get("audio_device", "auto")
        idx = self.audio_combo.findData(current_audio)
        self.audio_combo.setCurrentIndex(idx if idx >= 0 else 0)
        form.addRow("播放声音来源", self.audio_combo)

        self.language_combo = QComboBox()
        for key, label in LANGUAGE_LABELS.items():
            self.language_combo.addItem(label, key)
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(self.config.get("language", "auto"))))
        form.addRow("识别语言", self.language_combo)

        self.colloquial_check = QCheckBox("保留语气词、成语和网络用语（推荐）")
        self.colloquial_check.setChecked(bool(self.config.get("colloquial", True)))
        form.addRow("口语增强", self.colloquial_check)

        self.model_combo = QComboBox()
        for key, label in MODEL_LABELS.items():
            self.model_combo.addItem(label, key)
        self.model_combo.setCurrentIndex(max(0, self.model_combo.findData(self.config.get("model", "small"))))
        form.addRow("识别模型", self.model_combo)

        self.device_combo = QComboBox()
        self.device_combo.addItem("自动 · 优先使用 NVIDIA GPU", "auto")
        self.device_combo.addItem("CPU · 兼容模式", "cpu")
        self.device_combo.addItem("NVIDIA GPU · 需要 CUDA", "cuda")
        self.device_combo.setCurrentIndex(max(0, self.device_combo.findData(self.config.get("device", "auto"))))
        form.addRow("计算方式", self.device_combo)

        self.vad_combo = QComboBox()
        self.vad_combo.addItem("标准 · 推荐", 2)
        self.vad_combo.addItem("灵敏 · 适合音量较小或轻声说话", 1)
        vad_index = self.vad_combo.findData(int(self.config.get("vad_mode", 2)))
        self.vad_combo.setCurrentIndex(vad_index if vad_index >= 0 else 0)
        form.addRow("语音检测", self.vad_combo)

        root.addLayout(form)
        root.addWidget(self._line())

        section = QLabel("字幕外观")
        section.setObjectName("section")
        root.addWidget(section)

        style_form = QFormLayout()
        style_form.setHorizontalSpacing(18)
        style_form.setVerticalSpacing(12)
        self.font_slider = QSlider(Qt.Orientation.Horizontal)
        self.font_slider.setRange(18, 48)
        self.font_slider.setValue(int(self.config.get("font_size", 30)))
        self.font_value = QLabel(f"{self.font_slider.value()} px")
        self.font_slider.valueChanged.connect(lambda v: self.font_value.setText(f"{v} px"))
        style_form.addRow("字号", _slider_row(self.font_slider, self.font_value))

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(35, 100)
        self.opacity_slider.setValue(int(self.config.get("opacity", 84)))
        self.opacity_value = QLabel(f"{self.opacity_slider.value()}%")
        self.opacity_slider.valueChanged.connect(lambda v: self.opacity_value.setText(f"{v}%"))
        style_form.addRow("背景不透明度", _slider_row(self.opacity_slider, self.opacity_value))

        self.lines_spin = QSpinBox()
        self.lines_spin.setRange(1, 3)
        self.lines_spin.setValue(int(self.config.get("lines", 2)))
        style_form.addRow("最多显示行数", self.lines_spin)
        root.addLayout(style_form)

        self.click_check = QCheckBox("开启鼠标穿透（字幕不拦截点击，适合游戏）")
        self.click_check.setChecked(bool(self.config.get("click_through", False)))
        root.addWidget(self.click_check)

        hint = QLabel(
            "热键：Ctrl+Alt+S 显示/隐藏 · Ctrl+Shift+P 暂停 · Ctrl+Shift+L 鼠标穿透 · Ctrl+Shift+O 设置 · Ctrl+Shift+Q 退出\n"
            "切换模型后的首次使用需要下载模型文件；识别完全在本机进行。"
        )
        hint.setObjectName("subtitle")
        hint.setWordWrap(True)
        root.addWidget(hint)

        buttons = QHBoxLayout()
        reset = QPushButton("字幕回到屏幕顶部")
        reset.clicked.connect(lambda: self.reset_position_requested.emit())
        buttons.addWidget(reset)
        buttons.addStretch(1)
        box = QDialogButtonBox()
        cancel = box.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        save = box.addButton("保存", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setObjectName("primary")
        cancel.setObjectName("secondary")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        buttons.addWidget(box)
        root.addSpacing(4)
        root.addLayout(buttons)

    @staticmethod
    def _line() -> QFrame:
        line = QFrame()
        line.setObjectName("line")
        line.setFrameShape(QFrame.Shape.HLine)
        return line

    def result_config(self) -> dict:
        cfg = dict(self.config)
        cfg["audio_device"] = self.audio_combo.currentData()
        cfg["language"] = self.language_combo.currentData()
        cfg["colloquial"] = self.colloquial_check.isChecked()
        cfg["model"] = self.model_combo.currentData()
        cfg["device"] = self.device_combo.currentData()
        cfg["vad_mode"] = int(self.vad_combo.currentData())
        cfg["font_size"] = self.font_slider.value()
        cfg["opacity"] = self.opacity_slider.value()
        cfg["lines"] = self.lines_spin.value()
        cfg["click_through"] = self.click_check.isChecked()
        return cfg
