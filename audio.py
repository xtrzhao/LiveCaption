"""WASAPI loopback capture, voice activity detection and utterance segmentation."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Optional

import numpy as np
import soundcard as sc
import webrtcvad
from PySide6.QtCore import QObject, Signal
from scipy.signal import resample_poly

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
PRE_ROLL_FRAMES = 15          # 300 ms
END_SILENCE_FRAMES = 24       # 480 ms
MIN_SPEECH_FRAMES = 12        # 240 ms
MAX_SEGMENT_FRAMES = 900      # 18 s; long enough for natural sentences
PARTIAL_EVERY_FRAMES = 55     # ~1.1 s


class AudioSignals(QObject):
    level = Signal(float)
    speech_started = Signal(int)
    partial = Signal(object, int)
    final = Signal(object, int)
    status = Signal(str, str)
    error = Signal(str)


class AudioDevice:
    def __init__(self, device_id: str, name: str):
        self.id = device_id
        self.name = name

    def __str__(self) -> str:
        return self.name


def list_loopback_devices() -> list[AudioDevice]:
    devices: list[AudioDevice] = []
    seen: set[str] = set()
    try:
        speakers = sc.all_speakers()
    except Exception:
        log.exception("cannot enumerate speakers")
        return devices
    for speaker in speakers:
        if speaker.id in seen:
            continue
        seen.add(speaker.id)
        devices.append(AudioDevice(str(speaker.id), str(speaker.name)))
    return devices


def default_speaker_name() -> str:
    try:
        return str(sc.default_speaker().name)
    except Exception:
        return ""


def _resolve_microphone(device_id: str):
    if device_id and device_id != "auto":
        for speaker in sc.all_speakers():
            if str(speaker.id) == device_id:
                return sc.get_microphone(id=str(speaker.id), include_loopback=True), speaker
    speaker = sc.default_speaker()
    return sc.get_microphone(id=str(speaker.id), include_loopback=True), speaker


class Segmenter:
    """Turns 20 ms mono frames into speech segments, with rolling previews."""

    def __init__(self, signals: AudioSignals, vad_mode: int = 2):
        self.signals = signals
        self.vad = webrtcvad.Vad(max(0, min(3, int(vad_mode))))
        self._preroll: deque[np.ndarray] = deque(maxlen=PRE_ROLL_FRAMES)
        self._frames: list[np.ndarray] = []
        self._active = False
        self._speech_run = 0
        self._silence = 0
        self._voiced = 0
        self._frames_since_partial = 0
        self._generation = 0

    def reset(self) -> None:
        self._preroll.clear()
        self._frames.clear()
        self._active = False
        self._speech_run = 0
        self._silence = 0
        self._voiced = 0
        self._frames_since_partial = 0

    def _is_speech(self, frame: np.ndarray) -> bool:
        if frame.size != FRAME_SAMPLES:
            return False
        if float(np.sqrt(np.mean(frame * frame))) < 0.0009:
            return False
        pcm = np.clip(frame, -1.0, 1.0)
        pcm = (pcm * 32767.0).astype(np.int16)
        try:
            return bool(self.vad.is_speech(pcm.tobytes(), SAMPLE_RATE))
        except Exception:
            return False

    def feed(self, frame: np.ndarray) -> None:
        frame = np.asarray(frame, dtype=np.float32).reshape(-1)
        if frame.size != FRAME_SAMPLES:
            if frame.size < FRAME_SAMPLES:
                frame = np.pad(frame, (0, FRAME_SAMPLES - frame.size))
            else:
                frame = frame[:FRAME_SAMPLES]
        speech = self._is_speech(frame)

        if not self._active:
            self._preroll.append(frame)
            if speech:
                self._speech_run += 1
            else:
                self._speech_run = 0
            if self._speech_run >= 2:
                self._active = True
                self._generation += 1
                self._frames = list(self._preroll)
                self._silence = 0
                self._voiced = self._speech_run
                self._frames_since_partial = 0
                self.signals.speech_started.emit(self._generation)
                self._maybe_partial(force=True)
            return

        self._frames.append(frame)
        self._frames_since_partial += 1
        if speech:
            self._silence = 0
            self._voiced += 1
        else:
            self._silence += 1

        total = len(self._frames)
        if self._silence >= END_SILENCE_FRAMES:
            self._finish()
            return
        if total >= MAX_SEGMENT_FRAMES:
            self._finish()
            return
        if total >= 45 and self._frames_since_partial >= PARTIAL_EVERY_FRAMES:
            self._maybe_partial()

    def _maybe_partial(self, force: bool = False) -> None:
        if not self._active:
            return
        if not force and self._frames_since_partial < PARTIAL_EVERY_FRAMES:
            return
        if len(self._frames) < 30 or self._voiced < 12:
            return
        self._frames_since_partial = 0
        audio = np.concatenate(self._frames).copy()
        self.signals.partial.emit(audio, self._generation)

    def _finish(self) -> None:
        if not self._active:
            return
        frames = self._frames
        if self._silence > 2:
            frames = frames[: len(frames) - (self._silence - 2)]
        self._active = False
        self._preroll.clear()
        self._speech_run = 0
        audio = np.concatenate(frames).astype(np.float32) if frames else np.zeros(0, dtype=np.float32)
        voiced_enough = self._voiced >= MIN_SPEECH_FRAMES
        length_enough = len(frames) * FRAME_MS >= 300
        generation = self._generation
        log.debug(
            "segment done gen=%s frames=%s voiced=%s silence=%s",
            generation, len(frames), self._voiced, self._silence,
        )
        self._frames = []
        self._silence = 0
        self._voiced = 0
        self._frames_since_partial = 0
        if voiced_enough and length_enough and audio.size:
            self.signals.final.emit(audio, generation)

    def flush(self) -> None:
        if self._active:
            self._finish()


class AudioCapture:
    """Background loopback recorder.

    It reconnects automatically if the default output device changes or is
    unplugged.  Signals are emitted from the worker thread; Qt delivers them
    to the UI thread through the normal queued-connection path.
    """

    def __init__(self, device_id: str = "auto", vad_mode: int = 2):
        self.signals = AudioSignals()
        self.device_id = device_id
        self.vad_mode = vad_mode
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._segmenter = Segmenter(self.signals, vad_mode)
        self.device_name = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._segmenter.reset()
        self._thread = threading.Thread(target=self._run, name="audio-capture", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 1.5) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _run(self) -> None:
        self.signals.status.emit("starting", "正在连接电脑声音…")
        delay = 0.8
        while not self._stop.is_set():
            try:
                mic, speaker = _resolve_microphone(self.device_id)
                self.device_name = str(speaker.name)
                self._record_loop(mic, speaker)
                delay = 0.8
            except Exception as exc:  # noqa: BLE001 - device unplugged etc.
                if self._stop.is_set():
                    break
                log.warning("audio capture error: %s", exc)
                self.signals.status.emit("reconnecting", "声音设备不可用，正在重试…")
                self.signals.error.emit(str(exc))
                self._stop.wait(delay)
                delay = min(delay * 1.7, 5.0)
        self.signals.status.emit("stopped", "已停止")

    def _record_loop(self, mic, speaker) -> None:
        channels = max(1, min(2, int(getattr(speaker, "channels", 2) or 2)))
        last_rate_error = None
        for rate in (48000, 44100):
            if self._stop.is_set():
                return
            block = int(rate * FRAME_MS / 1000)
            try:
                with mic.recorder(samplerate=rate, channels=channels, blocksize=block) as recorder:
                    self.signals.status.emit("listening", f"正在聆听 · {speaker.name}")
                    self._segmenter.reset()
                    level_counter = 0
                    silent_started = time.monotonic()
                    while not self._stop.is_set():
                        data = recorder.record(numframes=block)
                        if data is None or len(data) == 0:
                            continue
                        if data.ndim > 1:
                            mono = data.mean(axis=1)
                        else:
                            mono = data
                        mono = np.asarray(mono, dtype=np.float32).reshape(-1)
                        if rate != SAMPLE_RATE:
                            mono = resample_poly(mono, SAMPLE_RATE, rate).astype(np.float32)
                        if mono.size < FRAME_SAMPLES:
                            mono = np.pad(mono, (0, FRAME_SAMPLES - mono.size))
                        elif mono.size > FRAME_SAMPLES:
                            mono = mono[:FRAME_SAMPLES]
                        level_counter += 1
                        if level_counter >= 3:
                            level_counter = 0
                            rms = float(np.sqrt(np.mean(mono * mono) + 1e-12))
                            db = 20.0 * np.log10(rms + 1e-8)
                            level = max(0.0, min(1.0, (db + 58.0) / 58.0))
                            self.signals.level.emit(level)
                            if rms > 0.0008:
                                silent_started = time.monotonic()
                            elif time.monotonic() - silent_started > 8.0:
                                # Emit occasional zero levels so the UI settles.
                                self.signals.level.emit(0.0)
                        self._segmenter.feed(mono)
                    self._segmenter.flush()
                    return
            except Exception as exc:  # noqa: BLE001 - try another sample rate
                last_rate_error = exc
                log.debug("cannot capture at %s Hz: %s", rate, exc)
                continue
        if last_rate_error:
            raise last_rate_error
