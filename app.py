"""LiveCaption — real-time, on-screen subtitles for PC audio.

Windows 10/11 · WASAPI loopback · faster-whisper · PySide6
"""
from __future__ import annotations

import ctypes
import logging
import logging.handlers
import os
import re
import sys
import threading
import time

from PySide6.QtCore import QLockFile, QTimer, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QSystemTrayIcon

from config import (
    APP_NAME, DATA_DIR, LOG_PATH, ensure_dirs, load_config, sanitize, save_config,
)
from hotkeys import HotkeyManager
from overlay import Overlay

log = logging.getLogger(__name__)


def setup_logging(debug: bool = False) -> None:
    ensure_dirs()
    handlers: list[logging.Handler] = [
        logging.handlers.RotatingFileHandler(
            LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8",
        )
    ]
    if debug:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    def handle_exception(exc_type, exc, tb):
        log.critical("unhandled exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = handle_exception


def make_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(12, 15, 22))
    painter.drawRoundedRect(2, 2, 60, 60, 15, 15)
    painter.setBrush(QColor(110, 231, 199))
    heights = [12, 26, 18, 32, 22]
    for i, height in enumerate(heights):
        x = 13 + i * 8
        painter.drawRoundedRect(x, 32 - height / 2, 4, height, 2, 2)
    painter.end()
    return QIcon(pix)


def apply_dark_palette(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#10131a"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#eef1f6"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#171b23"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#1c2230"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#eef1f6"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#202633"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#eef1f6"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#6ee7c7"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#07100d"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1a1f29"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#eef1f6"))
    app.setPalette(palette)


class Controller:
    def __init__(self, app: QApplication, config: dict):
        self.app = app
        self.config = config
        self.overlay = Overlay(config)
        self.asr: ASRWorker | None = None
        self.audio: AudioCapture | None = None
        self.paused = False
        self.model_ready = False
        self._shutting_down = False
        self._hotkeys = HotkeyManager()
        self._tray: QSystemTrayIcon | None = None
        self._settings_open = False
        self._last_audio_status = ("starting", "")
        self._last_final_text = ""
        self._last_final_at = 0.0

        self.overlay.settings_requested.connect(self.open_settings)
        self.overlay.pause_requested.connect(self.toggle_pause)
        self.overlay.quit_requested.connect(self.shutdown)
        self.overlay.position_changed.connect(self._on_position_changed)
        self.overlay.click_through_changed.connect(self._on_click_through_changed)
        self._build_tray()
        self.overlay.show()
        QTimer.singleShot(120, self._register_hotkeys)
        QTimer.singleShot(200, self.start_engine)

    # ---- engine ---------------------------------------------------------
    def start_engine(self) -> None:
        self.overlay.set_status("loading", "正在准备语音模型…")
        self._create_asr()

    def _create_asr(self) -> None:
        if self.asr and self.asr.is_alive():
            self.asr.stop()
            self.asr.join(timeout=1.0)
        self.model_ready = False
        self.asr = ASRWorker(
            self.config["model"], self.config["device"], self.config["language"],
            self.config.get("vad_mode", 2),
            self.config.get("colloquial", True),
        )
        self.asr.signals.state.connect(self._on_asr_state)
        self.asr.signals.progress.connect(self._on_asr_progress)
        self.asr.signals.ready.connect(self._on_asr_ready)
        self.asr.signals.partial.connect(self._on_partial)
        self.asr.signals.final.connect(self._on_final)
        self.asr.signals.error.connect(self._on_asr_error)
        self.asr.start()
        self.asr.load(self.config["model"], self.config["device"], self.config["language"])

    def _create_capture(self) -> None:
        self._stop_capture()
        capture = AudioCapture(self.config.get("audio_device", "auto"), self.config.get("vad_mode", 2))
        capture.signals.level.connect(lambda level, c=capture: self._on_level(c, level))
        capture.signals.speech_started.connect(lambda gen, c=capture: self._on_speech_started(c, gen))
        capture.signals.partial.connect(
            lambda audio, gen, c=capture: self._on_partial_audio(c, audio, gen)
        )
        capture.signals.final.connect(
            lambda audio, gen, c=capture: self._on_final_audio(c, audio, gen)
        )
        capture.signals.status.connect(
            lambda state, detail, c=capture: self._on_audio_status(c, state, detail)
        )
        capture.signals.error.connect(lambda msg, c=capture: self._on_audio_error(c, msg))
        self.audio = capture
        capture.start()

    def _stop_capture(self) -> None:
        capture = self.audio
        self.audio = None
        if capture:
            capture.stop()

    def _on_asr_state(self, state: str, text: str) -> None:
        if state == "ready":
            return
        if state == "downloading":
            self.overlay.set_status("loading", text)
            self.overlay.level.set_state("loading")
        elif state == "error":
            self.overlay.set_status("error", text)
            self._notify(text, warning=True)
        else:
            self.overlay.set_status("loading", text)

    def _on_asr_progress(self, percent: int, label: str) -> None:
        suffix = f"  {percent}%" if percent >= 0 else ""
        self.overlay.set_status("loading", label + suffix)

    def _on_asr_ready(self, device_label: str) -> None:
        self.model_ready = True
        log.info("engine ready: %s", device_label)
        self.overlay.level.set_state("paused" if self.paused else "listening")
        if not self.paused:
            self._create_capture()
            self.overlay.set_status("listening", f"正在聆听 · {default_speaker_name()}")
        else:
            self.overlay.set_paused(True)

    def _on_asr_error(self, message: str) -> None:
        log.error("asr error: %s", message)
        self.overlay.set_status("error", message)
        self._notify(message, warning=True)

    def _on_audio_status(self, capture: AudioCapture, state: str, detail: str) -> None:
        if self.audio is not capture:
            return
        if self._last_audio_status != (state, detail):
            log.info("audio state=%s detail=%s", state, detail)
        self._last_audio_status = (state, detail)
        if self.paused:
            return
        if state in ("listening", "starting", "reconnecting"):
            self.overlay.set_status(state, detail)
            if state == "listening":
                self.overlay.level.set_state("listening")
        elif state == "stopped":
            self.overlay.set_status("stopped", detail)

    def _on_audio_error(self, capture: AudioCapture, message: str) -> None:
        if self.audio is not capture:
            return
        log.warning("audio: %s", message)
        # The capture thread reconnects automatically; keep the UI calm.

    def _on_level(self, capture: AudioCapture, level: float) -> None:
        if self.audio is capture and not self.paused:
            self.overlay.set_level(level)

    def _on_speech_started(self, capture: AudioCapture, generation: int) -> None:
        if self.audio is capture:
            self.overlay.level.set_state("listening")

    def _on_partial_audio(self, capture: AudioCapture, audio, generation: int) -> None:
        if self.audio is capture and self.asr:
            self.asr.submit_partial(audio, generation)

    def _on_final_audio(self, capture: AudioCapture, audio, generation: int) -> None:
        if self.audio is capture and self.asr:
            self.asr.submit_final(audio, generation)

    def _on_partial(self, text: str, generation: int) -> None:
        if not self.paused:
            self.overlay.set_partial(text, generation)

    def _on_final(self, text: str, generation: int) -> None:
        now = time.monotonic()
        compact = re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)
        previous = re.sub(r"[\s\W_]+", "", self._last_final_text, flags=re.UNICODE)
        duplicate = bool(compact and previous) and (
            compact == previous
            or (len(compact) <= 8 and compact in previous and now - self._last_final_at < 3.0)
        )
        if duplicate:
            log.info("subtitle duplicate skipped [%s]: %s", generation, text)
            return
        log.info("subtitle final [%s]: %s", generation, text)
        self._last_final_text = text
        self._last_final_at = now
        if not self.paused:
            self.overlay.set_final(text, generation)

    # ---- controls -------------------------------------------------------
    def toggle_pause(self) -> None:
        self.set_paused(not self.paused)

    def set_paused(self, paused: bool) -> None:
        self.paused = bool(paused)
        log.info("paused=%s", self.paused)
        self.overlay.set_paused(self.paused)
        if self.paused:
            self._stop_capture()
            self.overlay.level.set_state("paused")
        else:
            if self.model_ready:
                self._create_capture()
                self.overlay.set_status("listening", f"正在聆听 · {default_speaker_name()}")
            else:
                self.overlay.set_status("loading", "正在准备语音模型…")
        self._update_tray_text()

    def toggle_visible(self) -> None:
        if self.overlay.isVisible():
            self.overlay.hide()
        else:
            self.overlay.show()
            self.overlay.raise_()
            self.overlay.apply_click_through(self.overlay._click_through, emit=False)
        log.info("overlay visible=%s", self.overlay.isVisible())
        self._update_tray_text()

    def toggle_click_through(self) -> None:
        self.overlay.apply_click_through(not self.overlay._click_through)
        self.config["click_through"] = self.overlay._click_through
        save_config(self.config)
        log.info("click_through=%s", self.overlay._click_through)

    def retry_engine(self) -> None:
        self.model_ready = False
        self._stop_capture()
        self.overlay.set_status("loading", "正在重新加载语音模型…")
        if self.asr and self.asr.is_alive():
            self.asr.load(self.config["model"], self.config["device"], self.config["language"])
        else:
            self._create_asr()

    def open_settings(self) -> None:
        if self._settings_open:
            return
        log.info("opening settings")
        self._settings_open = True
        try:
            dialog = SettingsDialog(self.config, None)
            dialog.reset_position_requested.connect(self.overlay.reset_position)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                new_config = sanitize(dialog.result_config())
                new_config["window_x"] = self.config.get("window_x")
                new_config["window_y"] = self.config.get("window_y")
                new_config["window_width"] = self.config.get("window_width", 980)
                self.apply_settings(new_config)
        finally:
            self._settings_open = False
            self.overlay.show()
            self.overlay.apply_click_through(self.overlay._click_through, emit=False)
            self.overlay._keep_on_top()

    def apply_settings(self, new_config: dict) -> None:
        old = dict(self.config)
        self.config.clear()
        self.config.update(new_config)
        self.overlay.config = self.config
        save_config(self.config)
        self.overlay.apply_style(
            self.config["font_size"], self.config["lines"], self.config["opacity"],
        )
        if self.overlay._click_through != self.config["click_through"]:
            self.overlay.apply_click_through(self.config["click_through"], emit=False)
        if self.asr:
            self.asr.set_language(self.config["language"])
            self.asr.set_colloquial(self.config.get("colloquial", True))
        engine_changed = (
            old.get("model") != self.config["model"]
            or old.get("device") != self.config["device"]
        )
        if engine_changed:
            self.model_ready = False
            self._stop_capture()
            self.overlay.set_status("loading", "正在切换语音模型…")
            if self.asr and self.asr.is_alive():
                self.asr.load(self.config["model"], self.config["device"], self.config["language"])
            else:
                self._create_asr()
        elif (
            old.get("audio_device") != self.config["audio_device"]
            or old.get("vad_mode") != self.config["vad_mode"]
        ):
            if self.model_ready and not self.paused:
                self._create_capture()
        self._update_tray_text()

    def _on_position_changed(self, x: int, y: int) -> None:
        self.config["window_x"] = int(x)
        self.config["window_y"] = int(y)
        save_config(self.config)

    def _on_click_through_changed(self, enabled: bool) -> None:
        self.config["click_through"] = bool(enabled)
        save_config(self.config)
        self._update_tray_text()

    # ---- tray -----------------------------------------------------------
    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("system tray unavailable")
            return
        self._tray = QSystemTrayIcon(make_icon(), self.app)
        self._tray.setToolTip("LiveCaption 实时字幕")
        menu = QMenu()
        self._show_action = QAction("隐藏字幕", menu)
        self._show_action.triggered.connect(lambda: self.toggle_visible())
        menu.addAction(self._show_action)
        self._pause_action = QAction("暂停聆听", menu)
        self._pause_action.triggered.connect(lambda: self.toggle_pause())
        menu.addAction(self._pause_action)
        self._click_action = QAction("鼠标穿透", menu)
        self._click_action.setCheckable(True)
        self._click_action.setChecked(self.overlay._click_through)
        self._click_action.triggered.connect(lambda: self.toggle_click_through())
        menu.addAction(self._click_action)
        menu.addSeparator()
        settings = QAction("设置…", menu)
        settings.triggered.connect(lambda: self.open_settings())
        menu.addAction(settings)
        retry = QAction("重新加载语音模型", menu)
        retry.triggered.connect(lambda: self.retry_engine())
        menu.addAction(retry)
        quit_action = QAction("退出", menu)
        quit_action.triggered.connect(lambda: self.shutdown())
        menu.addAction(quit_action)
        menu.aboutToShow.connect(self._update_tray_text)
        self._tray_menu = menu
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._tray_activated)
        self._tray.show()

    def _update_tray_text(self) -> None:
        if not self._tray:
            return
        if hasattr(self, "_show_action"):
            self._show_action.setText("隐藏字幕" if self.overlay.isVisible() else "显示字幕")
        if hasattr(self, "_pause_action"):
            self._pause_action.setText("继续聆听" if self.paused else "暂停聆听")
        if hasattr(self, "_click_action"):
            self._click_action.setChecked(self.overlay._click_through)

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_visible()

    def _notify(self, message: str, warning: bool = False) -> None:
        if self._tray and self._tray.isVisible():
            icon = QSystemTrayIcon.MessageIcon.Warning if warning else QSystemTrayIcon.MessageIcon.Information
            self._tray.showMessage("LiveCaption", message[:180], icon, 4500)

    # ---- hotkeys / shutdown --------------------------------------------
    def _register_hotkeys(self) -> None:
        try:
            hwnd = int(self.overlay.winId())
            self.overlay.hotkey_handler = self._hotkeys
            self._hotkeys.register(hwnd, {
                "S": self.toggle_visible,
                "P": self.toggle_pause,
                "L": self.toggle_click_through,
                "O": self.open_settings,
                "Q": self.shutdown,
            })
        except Exception:
            log.exception("hotkey registration failed")

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        log.info("shutting down")
        save_config(self.config)
        try:
            self._hotkeys.unregister()
        except Exception:
            pass
        try:
            self._stop_capture()
        except Exception:
            log.exception("could not stop audio capture")
        if self.asr:
            self.asr.stop()
        if self._tray:
            self._tray.hide()
        self.overlay.hide()
        # Never let a stuck native ASR/CUDA call keep the process alive.
        watchdog = threading.Timer(2.5, lambda: os._exit(0))
        watchdog.daemon = True
        watchdog.start()
        self.app.quit()


def run_demo(app: QApplication, config: dict) -> None:
    overlay = Overlay(config)
    app._demo_overlay = overlay  # keep the top-level widget alive
    overlay.show()
    overlay.set_status("listening", "正在聆听 · 扬声器 (示例)")
    overlay.set_final(
        "大家好，欢迎使用实时字幕工具。电脑里播放的声音，会在这里实时显示。",
        1,
    )
    log.info(
        "demo overlay visible=%s geometry=%s hwnd=%s",
        overlay.isVisible(), overlay.geometry(), int(overlay.winId()),
    )
    QTimer.singleShot(int(os.environ.get("LIVECAPTION_DEMO_MS", "60000")), app.quit)


def main() -> int:
    debug = "--debug" in sys.argv
    setup_logging(debug)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LiveCaption.Overlay")

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("LiveCaption")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(make_icon())
    apply_dark_palette(app)

    # soundcard initializes COM on import.  Import it only after Qt has set up
    # the main thread as STA, otherwise Qt's OleInitialize fails on Windows.
    from audio import AudioCapture, default_speaker_name
    from asr import ASRWorker
    from settings_dialog import SettingsDialog
    globals().update(
        AudioCapture=AudioCapture,
        default_speaker_name=default_speaker_name,
        ASRWorker=ASRWorker,
        SettingsDialog=SettingsDialog,
    )

    lock = QLockFile(os.path.join(DATA_DIR, "livecaption.lock"))
    lock.setStaleLockTime(15000)
    if not lock.tryLock(100):
        QMessageBox.information(None, "LiveCaption", "字幕工具已经在运行了。")
        return 0

    config = load_config()
    if "--demo" in sys.argv:
        run_demo(app, config)
        return app.exec()

    controller = Controller(app, config)
    app.aboutToQuit.connect(controller.shutdown)
    log.info("LiveCaption started, model=%s device=%s audio=%s", config["model"], config["device"], config["audio_device"])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
