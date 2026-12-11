"""Offline speech recognition worker (faster-whisper / CTranslate2)."""
from __future__ import annotations

import gc
import logging
import os
import queue
import re
import sysconfig
import threading
import time
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, Signal

import lexicon
import model_store
from config import MODELS_DIR

try:
    from opencc import OpenCC
    _T2S = OpenCC("t2s")
except Exception:  # optional at runtime
    _T2S = None

log = logging.getLogger(__name__)


def _setup_cuda_dlls() -> None:
    """Make pip-installed CUDA/cuDNN DLLs visible to CTranslate2."""
    try:
        purelib = sysconfig.get_paths()["purelib"]
    except Exception:
        return
    for sub in ("nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_nvrtc/bin"):
        path = os.path.join(purelib, *sub.split("/"))
        if os.path.isdir(path):
            try:
                os.add_dll_directory(path)
            except OSError:
                pass
            os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")


_setup_cuda_dlls()

from faster_whisper import WhisperModel  # noqa: E402  (after DLL setup)


class ASRSignals(QObject):
    state = Signal(str, str)          # state, text
    progress = Signal(int, str)       # percent (-1 = unknown), label
    ready = Signal(str)               # device description
    partial = Signal(str, int)
    final = Signal(str, int)
    error = Signal(str)


BAD_HALLUCINATIONS = {
    "谢谢观看", "感谢观看", "谢谢大家观看", "请不吝点赞", "请不吝点赞订阅",
    "订阅我的频道", "字幕由", "字幕提供", "amara.org", "thanks for watching",
    "thank you for watching", "subtitles by", "subscribe", "请订阅",
    "中文字幕由", "中文字幕组", "明镜与点点栏目", "本字幕由", "youtube",
    "不要润色", "逐字转写", "保留语气词", "口头禅", "网络用语",
    "以下是普通话口语", "普通话口语",
}

SOUND_TAG_RE = re.compile(
    r"[\[\(（【]\s*(音乐|背景音乐|笑声|掌声|欢呼|沉默|静音|music|laughter|applause|"
    r"silence|blank_audio|inaudible|sound)\s*[\]\)）】]",
    re.IGNORECASE,
)
CJK_SPACE_RE = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
SPACE_RE = re.compile(r"\s+")
WATERMARK_RE = re.compile(
    r"(?:本?字幕|字幕组)\s*(?:by|由|[:：])\s*[^\s，。！？]{0,24}",
    re.IGNORECASE,
)
FILLER_RE = re.compile(
    r"^(?:嗯+|啊+|哦+|呃+|哎+|欸+|咦+|唉+|喂+|哈+|呀+|吧|呢|嘛|呗|我靠|我去|好家伙)[。！？，、…\s]*$"
)


def clean_text(text: str, partial: bool = False) -> str:
    text = text.strip()
    text = WATERMARK_RE.sub("", text).strip()
    text = SOUND_TAG_RE.sub("", text)
    text = text.replace("♪", "").replace("♫", "").replace("\u200b", "").strip()
    text = CJK_SPACE_RE.sub("", text)
    text = SPACE_RE.sub(" ", text).strip(" -—")
    compact = re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE).lower()
    if not compact:
        return ""
    for bad in BAD_HALLUCINATIONS:
        if compact == bad or (not partial and compact.endswith(bad) and len(compact) <= len(bad) + 2):
            return ""
    if not partial and len(compact) > 10 and len(set(compact)) <= 2:
        return ""
    if not partial and len(compact) >= 8:
        most = max(compact.count(ch) for ch in set(compact))
        if most / len(compact) > 0.65:
            return ""
    return text


class ASRWorker(threading.Thread):
    """A single-purpose recognition thread with final-utterance priority."""

    def __init__(self, model_size: str, device: str, language: str, vad_mode: int = 2,
                 colloquial: bool = True):
        super().__init__(name="asr-worker", daemon=True)
        self.signals = ASRSignals()
        self._model_size = model_size
        self._device_pref = device
        self._language = language
        self._colloquial = bool(colloquial)
        self._last_language: Optional[str] = None
        self._commands: queue.Queue = queue.Queue()
        self._partial_lock = threading.Lock()
        self._pending_partial: Optional[tuple[np.ndarray, int]] = None
        self._finalized: set[int] = set()
        self._stop_event = threading.Event()
        self._model: Optional[WhisperModel] = None
        self._actual_device = ""
        self._loaded_key: Optional[tuple[str, str]] = None

    # ---- thread-safe API -------------------------------------------------
    def load(self, model_size: str, device: str, language: str) -> None:
        self._language = language
        self._commands.put(("load", model_size, device))

    def set_language(self, language: str) -> None:
        self._language = language
        self._last_language = None

    def set_colloquial(self, enabled: bool) -> None:
        self._colloquial = bool(enabled)

    def submit_partial(self, audio: np.ndarray, generation: int) -> None:
        if generation in self._finalized:
            return
        with self._partial_lock:
            self._pending_partial = (np.asarray(audio, dtype=np.float32), generation)

    def submit_final(self, audio: np.ndarray, generation: int) -> None:
        with self._partial_lock:
            if self._pending_partial and self._pending_partial[1] >= generation:
                self._pending_partial = None
        self._commands.put(("final", np.asarray(audio, dtype=np.float32), generation))

    def stop(self) -> None:
        self._stop_event.set()
        self._commands.put(("stop",))

    # ---- worker ----------------------------------------------------------
    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                command = self._commands.get(timeout=0.12)
            except queue.Empty:
                self._process_partial()
                continue
            kind = command[0]
            if kind == "stop":
                break
            if kind == "load":
                self._load_model(command[1], command[2])
                continue
            if kind == "final":
                self._process_final(command[1], command[2])
                continue
        self._model = None
        gc.collect()

    def _set_state(self, state: str, text: str) -> None:
        self.signals.state.emit(state, text)

    def _load_model(self, model_size: str, device_pref: str) -> None:
        self._model = None
        gc.collect()
        self._actual_device = ""
        self._loaded_key = None
        self._last_language = None
        self._finalized.clear()
        with self._partial_lock:
            self._pending_partial = None
        self._set_state("loading", f"正在准备 {model_size} 语音模型…")
        try:
            path = model_store.download_model(
                model_size, MODELS_DIR,
                progress=self._on_download_progress,
                cancel=self._stop_event,
            )
        except InterruptedError:
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("model download failed")
            self.signals.error.emit(f"无法准备语音模型：{exc}")
            self._set_state("error", "语音模型准备失败")
            return
        if self._stop_event.is_set():
            return
        self._set_state("loading", "正在加载语音模型…")
        attempts: list[tuple[str, str]] = []
        if device_pref == "cuda":
            attempts.append(("cuda", "float16"))
        elif device_pref == "auto":
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    attempts.append(("cuda", "float16"))
            except Exception:
                pass
        attempts.append(("cpu", "int8"))
        last_error: Optional[Exception] = None
        for device, compute in attempts:
            if self._stop_event.is_set():
                return
            try:
                t0 = time.time()
                model = WhisperModel(
                    path,
                    device=device,
                    compute_type=compute,
                    cpu_threads=min(8, os.cpu_count() or 4),
                    local_files_only=True,
                )
                self._model = model
                self._actual_device = device
                self._loaded_key = (model_size, device)
                label = "GPU" if device == "cuda" else f"CPU · {min(8, os.cpu_count() or 4)} 线程"
                log.info("model %s loaded on %s in %.2fs", model_size, device, time.time() - t0)
                self._set_state("ready", f"{label} · whisper-{model_size}")
                self.signals.ready.emit(label)
                return
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                log.warning("cannot load model on %s: %s", device, exc)
                self._set_state("loading", "GPU 不可用，改用 CPU…" if device == "cuda" else "正在加载语音模型…")
        self.signals.error.emit(f"语音模型加载失败：{last_error}")
        self._set_state("error", "语音模型加载失败")

    def _on_download_progress(self, name: str, done: int, total: int) -> None:
        if total:
            percent = int(done * 100 / total)
            label = f"首次使用，正在下载语音模型 · {done / 1e6:.0f}/{total / 1e6:.0f} MB"
        else:
            percent = -1
            label = "首次使用，正在下载语音模型…"
        self.signals.progress.emit(percent, label)
        self._set_state("downloading", label)

    def _language_arg(self) -> Optional[str]:
        lang = self._language
        return None if lang in (None, "", "auto") else lang

    def _transcribe(self, audio: np.ndarray, partial: bool) -> str:
        if self._model is None:
            return ""
        duration = audio.size / 16000.0
        if duration < 0.25:
            return ""
        language_arg = self._language_arg()
        prompt_language = language_arg or (
            self._last_language if self._last_language in ("zh", "en") else None
        )
        initial_prompt, hotwords = lexicon.make_prompt(prompt_language, self._colloquial)
        short = duration < 1.2
        try:
            segments, info = self._model.transcribe(
                audio,
                language=language_arg,
                task="transcribe",
                beam_size=1 if partial else 2,
                best_of=1,
                temperature=0.0,
                condition_on_previous_text=False,
                vad_filter=False,
                without_timestamps=True,
                word_timestamps=False,
                initial_prompt=initial_prompt,
                hotwords=hotwords,
            )
            pieces = []
            logprobs = []
            no_speech = []
            for seg in segments:
                text = seg.text
                if not text:
                    continue
                if getattr(seg, "compression_ratio", 0.0) > 2.7:
                    continue
                lp = float(getattr(seg, "avg_logprob", 0.0))
                ns = float(getattr(seg, "no_speech_prob", 0.0))
                # Very short clips are often just "嗯/啊/欸"; don't discard
                # them for low confidence alone.
                if lp < (-2.3 if short else -1.9):
                    continue
                if ns > (0.95 if short else 0.85) and lp < (-1.2 if short else -0.8):
                    continue
                pieces.append(text)
                logprobs.append(lp)
                no_speech.append(ns)
            if not pieces:
                return ""
            if not partial and no_speech and min(no_speech) > (0.97 if short else 0.92):
                return ""
            if logprobs and max(logprobs) < (-2.0 if short else -1.6):
                return ""
            text = clean_text("".join(pieces), partial=partial)
            if not text:
                return ""
            language = str(getattr(info, "language", "") or "").lower()
            if language.startswith("zh"):
                if _T2S is not None:
                    text = _T2S.convert(text)
                text = re.sub(r"(?<=[\u3400-\u9fff]),", "，", text)
                text = re.sub(r"(?<=[\u3400-\u9fff])\.", "。", text)
                text = re.sub(r"(?<=[\u3400-\u9fff])\?", "？", text)
                text = re.sub(r"(?<=[\u3400-\u9fff])!", "！", text)
                text = re.sub(r"(?<=[\u3400-\u9fff]):", "：", text)
                text = lexicon.correct(text)
            if language and float(getattr(info, "language_probability", 0.0)) > 0.5:
                self._last_language = language
            return text
        except Exception as exc:  # noqa: BLE001
            log.exception("transcription failed")
            self._set_state("error", f"识别出错：{exc}")
            return ""

    def _process_partial(self) -> None:
        with self._partial_lock:
            pending = self._pending_partial
            self._pending_partial = None
        if not pending or self._model is None:
            return
        audio, generation = pending
        text = self._transcribe(audio, partial=True)
        if text:
            self.signals.partial.emit(text, generation)

    def _process_final(self, audio: np.ndarray, generation: int) -> None:
        if self._model is None:
            return
        text = self._transcribe(audio, partial=False)
        self._finalized.add(generation)
        # Keep the set small; generations increase monotonically.
        if len(self._finalized) > 64:
            self._finalized = set(sorted(self._finalized)[-32:])
        if text:
            self.signals.final.emit(text, generation)
