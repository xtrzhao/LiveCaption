"""Frameless, always-on-top caption overlay."""
from __future__ import annotations

import logging
import math

from PySide6.QtCore import (
    QEasingCurve, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient, QPainter, QPainterPath,
    QPen, QTextLayout, QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QHBoxLayout, QMenu, QVBoxLayout, QWidget,
)

import winutil

log = logging.getLogger(__name__)

SHADOW = 10
CARD_RADIUS = 18
LEVEL_WIDTH = 30
CONTROLS_WIDTH = 3 * 28 + 2 * 2
TEXT_GAP = 10
EDGE_LEFT = 20
EDGE_RIGHT = 14


class CaptionText(QWidget):
    content_changed = Signal()

    def __init__(self, font_size: int = 30, max_lines: int = 2, parent=None):
        super().__init__(parent)
        self._text = ""
        self._hint = ""
        self._hint_color = QColor(190, 197, 210, 190)
        self._partial = False
        self._font_size = font_size
        self._max_lines = max_lines
        self._reveal = 1.0
        self._anim: QVariantAnimation | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().verticalPolicy())

    def _font(self) -> QFont:
        font = QFont()
        font.setFamilies(["Microsoft YaHei UI", "Segoe UI", "Segoe UI Variable Display"])
        font.setPixelSize(self._font_size)
        font.setWeight(QFont.Weight.DemiBold)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        return font

    def set_style(self, font_size: int, max_lines: int) -> None:
        self._font_size = font_size
        self._max_lines = max_lines
        self.updateGeometry()
        self.update()
        self.content_changed.emit()

    def set_text(self, text: str, partial: bool = False, animate: bool = True) -> None:
        text = (text or "").strip()
        changed = text != self._text or partial != self._partial
        self._text = text
        self._partial = partial
        if text:
            self._hint = ""
        if changed and animate and text and not partial:
            self._reveal = 0.35
            if self._anim:
                self._anim.stop()
            anim = QVariantAnimation(self)
            anim.setStartValue(0.35)
            anim.setEndValue(1.0)
            anim.setDuration(150)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.valueChanged.connect(self._on_reveal)
            anim.finished.connect(lambda: setattr(self, "_reveal", 1.0))
            self._anim = anim
            anim.start()
        else:
            self._reveal = 1.0
        self.updateGeometry()
        self.update()
        self.content_changed.emit()

    def set_hint(self, text: str, error: bool = False) -> None:
        self._text = ""
        self._hint = text or ""
        self._hint_color = QColor(255, 170, 160, 220) if error else QColor(190, 197, 210, 190)
        self.updateGeometry()
        self.update()
        self.content_changed.emit()

    def _on_reveal(self, value) -> None:
        self._reveal = float(value)
        self.update()

    def _lines(self, width: int) -> list[str]:
        text = self._text
        if not text:
            return []
        width = max(40, int(width))
        font = self._font()
        layout = QTextLayout(text, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        option.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.setTextOption(option)
        layout.beginLayout()
        raw = []
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            raw.append((line.textStart(), line.textLength()))
        layout.endLayout()
        if not raw:
            return [text]
        metrics = QFontMetrics(font)
        visible = raw[: self._max_lines]
        out = []
        for index, (start, length) in enumerate(visible):
            piece = text[start:start + length].strip()
            if index == self._max_lines - 1 and len(raw) > self._max_lines:
                piece = metrics.elidedText(text[start:], Qt.TextElideMode.ElideRight, width).strip()
            out.append(piece)
        return [line for line in out if line]

    def _vpad(self) -> int:
        return max(4, int(self._font_size * 0.22))

    def height_for_width(self, width: int) -> int:
        pad = self._vpad()
        if not self._text:
            if self._hint:
                return max(26, int(self._font_size * 0.72) + 4) + pad
            return 0
        metrics = QFontMetrics(self._font())
        line_height = metrics.height() + max(2, int(self._font_size * 0.08))
        return max(1, min(self._max_lines, len(self._lines(width)))) * line_height + 2 * pad

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        width = self.width()
        if not self._text:
            if not self._hint:
                return
            font = self._font()
            font.setPixelSize(max(16, int(self._font_size * 0.68)))
            font.setWeight(QFont.Weight.Medium)
            painter.setFont(font)
            painter.setPen(self._hint_color)
            rect = self.rect()
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._hint)
            return
        font = self._font()
        painter.setFont(font)
        metrics = QFontMetrics(font)
        line_height = metrics.height() + max(2, int(self._font_size * 0.08))
        lines = self._lines(width)
        top = self._vpad() + max(0, (self.height() - 2 * self._vpad() - line_height * len(lines)) // 2)
        scale = max(1.0, self._font_size / 30.0)
        color = QColor(246, 248, 252, 255 if not self._partial else 205)
        color.setAlphaF(color.alphaF() * self._reveal)
        shadow = QColor(0, 0, 0, int(165 * self._reveal))
        for i, line in enumerate(lines):
            advance = metrics.horizontalAdvance(line)
            x = (width - advance) / 2.0
            baseline = top + i * line_height + metrics.ascent()
            painter.setPen(QPen(shadow))
            for dx, dy in ((-1.1 * scale, 0), (1.1 * scale, 0), (0, -1.1 * scale),
                           (0, 1.2 * scale), (0, 2.0 * scale)):
                painter.drawText(QPointF(x + dx, baseline + dy), line)
            painter.setPen(QPen(color))
            painter.drawText(QPointF(x, baseline), line)


class LevelDot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(LEVEL_WIDTH, LEVEL_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._state = "loading"
        self._level = 0.0
        self._target = 0.0
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(45)

    def set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.update()

    def set_level(self, level: float) -> None:
        self._target = max(0.0, min(1.0, float(level)))

    def _tick(self) -> None:
        self._phase = (self._phase + 0.10) % (math.pi * 2)
        self._level += (self._target - self._level) * 0.30
        if self._state in ("listening", "speech", "paused", "error"):
            self.update()
        else:
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        if self._state in ("loading", "downloading", "starting"):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 16))
            painter.drawEllipse(rect)
            pen = QPen(QColor(110, 231, 199, 230), 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            start = int((self._phase * 180 / math.pi - 90) * 16)
            painter.drawArc(rect.adjusted(3, 3, -3, -3), start, 100 * 16)
            return
        if self._state == "error":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 120, 120, 235))
            painter.drawEllipse(QRectF(9, 9, 12, 12))
            return
        if self._state == "paused":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(245, 201, 122, 230))
            painter.drawEllipse(QRectF(8, 8, 14, 14))
            return
        # Live waveform: four little rounded bars.
        color = QColor(110, 231, 199, 235)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        base = [0.36, 0.72, 0.50, 0.84]
        for i, factor in enumerate(base):
            pulse = 0.35 + 0.65 * min(1.0, self._level * 3.2 * factor + 0.10)
            height = 5 + 17 * pulse * factor
            x = 7.0 + i * 4.6
            painter.drawRoundedRect(QRectF(x, 15 - height / 2, 2.7, height), 1.3, 1.3)
        painter.setBrush(QColor(110, 231, 199, 40))
        painter.drawEllipse(QRectF(1.5, 1.5, 27, 27))


class IconButton(QAbstractButton):
    def __init__(self, kind: str, tooltip: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._hover = False
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 24))
            painter.drawRoundedRect(QRectF(0.5, 0.5, 25, 25), 8, 8)
        color = QColor(255, 255, 255, 225 if self._hover else 145)
        pen = QPen(color, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.kind == "pause":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(8, 7, 3, 12), 1.3, 1.3)
            painter.drawRoundedRect(QRectF(15, 7, 3, 12), 1.3, 1.3)
        elif self.kind == "play":
            path = QPainterPath()
            path.moveTo(9, 7)
            path.lineTo(18, 13)
            path.lineTo(9, 19)
            path.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPath(path)
        elif self.kind == "close":
            painter.drawLine(QPointF(8, 8), QPointF(18, 18))
            painter.drawLine(QPointF(18, 8), QPointF(8, 18))
        elif self.kind == "settings":
            for y, knob in ((7.5, 15.5), (13.0, 10.0), (18.5, 17.0)):
                painter.drawLine(QPointF(6.5, y), QPointF(19.5, y))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(QRectF(knob - 2.0, y - 2.0, 4.0, 4.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(pen)

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.update()


class Overlay(QWidget):
    settings_requested = Signal()
    quit_requested = Signal()
    pause_requested = Signal()
    click_through_changed = Signal(bool)
    position_changed = Signal(int, int)

    def __init__(self, config: dict):
        super().__init__(None)
        self.config = config
        self._hwnd = 0
        self._click_through = bool(config.get("click_through", False))
        self.hotkey_handler = None
        self._paused = False
        self._status_state = "loading"
        self._status_detail = ""
        self._generation = -1
        self._last_final_generation = -1
        self._drag_offset: QPoint | None = None
        self._dragging = False
        self._hovered = False
        self._width = int(config.get("window_width", 980))
        self.setWindowTitle("LiveCaption")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setToolTip("拖动移动 · 右键菜单 · Ctrl+Alt+S 隐藏 / 显示")

        self.text = CaptionText(int(config["font_size"]), int(config["lines"]), self)
        self.text.content_changed.connect(self._sync_height)
        self.level = LevelDot(self)
        self.pause_btn = IconButton("pause", "暂停 / 继续  (Ctrl+Alt+P)", self)
        self.settings_btn = IconButton("settings", "设置  (Ctrl+Alt+O)", self)
        self.close_btn = IconButton("close", "退出", self)
        self.pause_btn.clicked.connect(lambda: self.pause_requested.emit())
        self.settings_btn.clicked.connect(lambda: self.settings_requested.emit())
        self.close_btn.clicked.connect(lambda: self.quit_requested.emit())

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(2)
        controls.addWidget(self.pause_btn)
        controls.addWidget(self.settings_btn)
        controls.addWidget(self.close_btn)
        controls_wrap = QWidget(self)
        controls_wrap.setLayout(controls)
        controls_wrap.setFixedWidth(CONTROLS_WIDTH)
        controls_wrap.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        controls_wrap.setStyleSheet("background: transparent;")

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(TEXT_GAP)
        row.addWidget(self.level, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.text, 1, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(controls_wrap, 0, Qt.AlignmentFlag.AlignVCenter)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(
            SHADOW + EDGE_LEFT, SHADOW + 12, SHADOW + EDGE_RIGHT, SHADOW + 12,
        )
        outer.addLayout(row)

        self.setFixedWidth(self._width)
        self._sync_height()
        self._apply_position()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._keep_on_top)
        self._timer.start(1200)
        self.set_status("loading", "正在准备语音模型…")

    # ---- geometry --------------------------------------------------------
    def _text_width(self) -> int:
        return max(260, self._width - 2 * SHADOW - EDGE_LEFT - EDGE_RIGHT
                   - LEVEL_WIDTH - TEXT_GAP - CONTROLS_WIDTH - 2)

    def _sync_height(self) -> None:
        if not hasattr(self, "text"):
            return
        text_width = self._text_width()
        height = self.text.height_for_width(text_width)
        self.text.setFixedWidth(text_width)
        self.text.setFixedHeight(max(1, height))
        target = max(62, int(height + 2 * (SHADOW + 12)))
        if self.height() != target:
            self.setFixedHeight(target)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_height()

    def _apply_position(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            self.move(100, 40)
            return
        area = screen.availableGeometry()
        width = min(self._width, max(560, area.width() - 40))
        if width != self._width:
            self._width = width
            self.setFixedWidth(width)
            self._sync_height()
        x = self.config.get("window_x")
        y = self.config.get("window_y")
        if x is None or y is None:
            x = area.x() + (area.width() - width) // 2
            y = area.y() + 18
        else:
            x, y = int(x), int(y)
            too_high = y < area.y()
            too_low = y > area.bottom() - 70
            if not self._is_position_visible(x, y) or too_high or too_low:
                x = area.x() + (area.width() - width) // 2
                y = area.y() + 18
        self.move(x, y)

    def _is_position_visible(self, x: int, y: int) -> bool:
        for screen in QGuiApplication.screens():
            area = screen.availableGeometry()
            if area.intersects(QRectF(x, y, self._width, 80).toRect()):
                return True
        return False

    def reset_position(self) -> None:
        self.config["window_x"] = None
        self.config["window_y"] = None
        self._apply_position()
        self.position_changed.emit(self.x(), self.y())

    # ---- Win32 / topmost ------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._hwnd = winutil.hwnd_of(self)
        winutil.apply_overlay_styles(self._hwnd, self._click_through)
        self._keep_on_top()

    def _keep_on_top(self) -> None:
        if self.isVisible() and self._hwnd:
            winutil.reassert_topmost(self._hwnd)

    def nativeEvent(self, event_type, message):
        if self.hotkey_handler is not None and self.hotkey_handler.handle_native(message):
            return True, 0
        return super().nativeEvent(event_type, message)

    def apply_click_through(self, enabled: bool, emit: bool = True) -> None:
        self._click_through = bool(enabled)
        self.config["click_through"] = self._click_through
        self._hwnd = self._hwnd or winutil.hwnd_of(self)
        winutil.apply_overlay_styles(self._hwnd, self._click_through)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if emit:
            self.click_through_changed.emit(self._click_through)

    # ---- caption API ----------------------------------------------------
    def set_status(self, state: str, detail: str = "") -> None:
        self._status_state = state
        self._status_detail = detail
        self.level.set_state("paused" if self._paused else state)
        if self._paused:
            if not self.text._text:
                self.text.set_hint("字幕已暂停")
            return
        if state in ("loading", "downloading", "starting", "reconnecting"):
            label = detail or "正在准备语音模型…"
            self.text.set_hint(label)
        elif state == "error":
            self.text.set_hint(detail or "出现错误", error=True)
        elif state == "listening":
            if not self.text._text:
                self.text.set_hint("正在聆听电脑声音…")
            self.setToolTip(f"正在聆听 · {detail}\n拖动移动 · 右键菜单 · Ctrl+Alt+S 隐藏")
        elif state == "stopped":
            self.text.set_hint("聆听已停止")

    def set_level(self, level: float) -> None:
        self.level.set_level(level)

    def set_partial(self, text: str, generation: int) -> None:
        if generation < self._generation:
            return
        if generation > self._generation:
            self._generation = generation
        self.text.set_text(text, partial=True, animate=False)

    def set_final(self, text: str, generation: int) -> None:
        if generation < self._last_final_generation or generation < self._generation:
            return
        self._last_final_generation = generation
        self._generation = max(self._generation, generation)
        self.text.set_text(text, partial=False, animate=True)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self.pause_btn.set_kind("play" if paused else "pause")
        self.level.set_state("paused" if paused else self._status_state)
        if paused:
            if not self.text._text:
                self.text.set_hint("字幕已暂停")
        else:
            if not self.text._text:
                self.text.set_hint("正在聆听电脑声音…")
        self.update()

    def apply_style(self, font_size: int, lines: int, opacity: int) -> None:
        self.text.set_style(font_size, lines)
        self.config["font_size"] = font_size
        self.config["lines"] = lines
        self.config["opacity"] = opacity
        self._sync_height()
        self.update()

    # ---- painting -------------------------------------------------------
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        opacity = max(0.30, min(1.0, float(self.config.get("opacity", 84)) / 100.0))
        card = QRectF(SHADOW, SHADOW - 2, self.width() - 2 * SHADOW, self.height() - 2 * SHADOW + 2)
        # Soft shadow layers.
        for i in range(7, 0, -1):
            alpha = max(0, 3 + int((7 - i) * 1.6))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(card.adjusted(-i, -i + 3, i, i + 3), CARD_RADIUS + i, CARD_RADIUS + i)
        body = QColor(9, 11, 17)
        body.setAlphaF(opacity)
        painter.setBrush(body)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.drawRoundedRect(card, CARD_RADIUS, CARD_RADIUS)
        # Faint top sheen that fades into the body.
        sheen_height = min(52, card.height() * 0.55)
        sheen = QRectF(card.left() + 1, card.top() + 1, card.width() - 2, sheen_height)
        grad = QLinearGradient(sheen.left(), sheen.top(), sheen.left(), sheen.bottom())
        grad.setColorAt(0.0, QColor(255, 255, 255, 22))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawRoundedRect(sheen, CARD_RADIUS - 1, CARD_RADIUS - 1)
        # Accent line.
        accent = QRectF(card.left() + 26, card.top() + 1, max(30, card.width() - 52), 1.2)
        painter.setBrush(QColor(110, 231, 199, 55))
        painter.drawRoundedRect(accent, 1, 1)

    # ---- mouse / menu ---------------------------------------------------
    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if not self._dragging:
                self._dragging = True
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None and event.button() == Qt.MouseButton.LeftButton:
            self.config["window_x"] = self.x()
            self.config["window_y"] = self.y()
            self.position_changed.emit(self.x(), self.y())
        self._drag_offset = None
        self._dragging = False
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        # Alt+F4 / a programmatic close should quit the whole app, not leave a
        # hidden tray-only process behind.
        event.ignore()
        self.quit_requested.emit()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background:#171a22; color:#f2f4f8; border:1px solid #2c313d;"
            " border-radius:8px; padding:5px; }"
            " QMenu::item { padding:7px 26px 7px 14px; border-radius:5px; }"
            " QMenu::item:selected { background:#2a303c; }"
        )
        action = menu.addAction("继续聆听" if self._paused else "暂停聆听")
        action.triggered.connect(lambda: self.pause_requested.emit())
        click_action = menu.addAction("取消鼠标穿透" if self._click_through else "开启鼠标穿透")
        click_action.triggered.connect(lambda: self.apply_click_through(not self._click_through))
        menu.addSeparator()
        settings = menu.addAction("设置…")
        settings.triggered.connect(lambda: self.settings_requested.emit())
        reset = menu.addAction("回到屏幕顶部")
        reset.triggered.connect(lambda: self.reset_position())
        menu.addSeparator()
        quit_action = menu.addAction("退出 LiveCaption")
        quit_action.triggered.connect(lambda: self.quit_requested.emit())
        menu.exec(event.globalPos())
