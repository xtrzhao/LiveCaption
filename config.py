"""Configuration and app paths for LiveCaption."""
from __future__ import annotations

import copy
import json
import os
from typing import Any

APP_NAME = "LiveCaption"
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
MODELS_DIR = os.path.join(ROOT, "models")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LOG_PATH = os.path.join(DATA_DIR, "livecaption.log")

DEFAULTS: dict[str, Any] = {
    "language": "auto",       # auto | zh | en
    "model": "medium",        # tiny | base | small | medium
    "colloquial": True,       # keep fillers / idiom & slang hints
    "device": "auto",         # auto | cpu | cuda
    "audio_device": "auto",   # auto | speaker id
    "font_size": 30,
    "opacity": 84,
    "lines": 2,
    "click_through": False,
    "window_x": None,
    "window_y": None,
    "window_width": 980,
    "vad_mode": 2,
}

MODEL_LABELS = {
    "tiny": "极速 · tiny（约 75 MB）",
    "base": "轻量 · base（约 145 MB）",
    "small": "快速 · small（约 480 MB）",
    "medium": "推荐 · medium（约 1.5 GB，口语/成语更准）",
}

LANGUAGE_LABELS = {
    "auto": "自动识别（中/英等）",
    "zh": "中文",
    "en": "English",
}


def ensure_dirs() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(MODELS_DIR, exist_ok=True)


def load_config() -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULTS)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if isinstance(saved, dict):
            cfg.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return sanitize(cfg)


def sanitize(cfg: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULTS)
    out.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    if out["language"] not in LANGUAGE_LABELS:
        out["language"] = "auto"
    if out["model"] not in MODEL_LABELS:
        out["model"] = "small"
    if out["device"] not in ("auto", "cpu", "cuda"):
        out["device"] = "auto"
    out["font_size"] = max(18, min(48, int(out["font_size"])))
    out["opacity"] = max(30, min(100, int(out["opacity"])))
    out["lines"] = max(1, min(3, int(out["lines"])))
    out["vad_mode"] = max(0, min(3, int(out["vad_mode"])))
    out["window_width"] = max(560, min(1800, int(out["window_width"])))
    out["click_through"] = bool(out["click_through"])
    out["colloquial"] = bool(out["colloquial"])
    for key in ("window_x", "window_y"):
        if out[key] is not None:
            try:
                out[key] = int(out[key])
            except (TypeError, ValueError):
                out[key] = None
    return out


def save_config(cfg: dict[str, Any]) -> None:
    ensure_dirs()
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)
