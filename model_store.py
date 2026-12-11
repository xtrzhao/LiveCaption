"""Download and locate CTranslate2 Whisper models without huggingface_hub.

Some Windows sandboxes reject the temporary ACLs created by Hugging Face's
snapshot downloader, so we fetch the handful of files CTranslate2 needs
directly and atomically rename them into place. Downloads can be resumed.
"""
from __future__ import annotations

import os
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

MODEL_SIZES = ("tiny", "base", "small", "medium")
REQUIRED_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
MODEL_DOWNLOAD_MB = {"tiny": 75, "base": 145, "small": 484, "medium": 1530}
DEFAULT_MIRRORS = ("https://hf-mirror.com", "https://huggingface.co")

Progress = Callable[[str, int, int], None]


def model_dir(root: str, size: str) -> str:
    return os.path.join(root, f"faster-whisper-{size}")


def is_ready(path: str, size: str = "") -> bool:
    if not all(os.path.isfile(os.path.join(path, name)) for name in REQUIRED_FILES):
        return False
    minimum = {"tiny": 50, "base": 100, "small": 300, "medium": 1000}.get(size, 20) * 1024 * 1024
    try:
        return os.path.getsize(os.path.join(path, "model.bin")) >= minimum
    except OSError:
        return False


def _download(url: str, dest: str, name: str, progress: Optional[Progress],
              cancel=None) -> None:
    part = dest + ".part"
    existing = os.path.getsize(part) if os.path.exists(part) else 0
    headers = {"User-Agent": "LiveCaption/1.0"}
    if existing:
        headers["Range"] = f"bytes={existing}-"
    request = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and os.path.exists(part):
            os.replace(part, dest)
            return
        raise
    total_header = response.headers.get("Content-Length")
    total = int(total_header) + existing if total_header else 0
    mode = "ab" if existing and response.status == 206 else "wb"
    if mode == "wb":
        existing = 0
    done = existing
    last = 0.0
    with response, open(part, mode) as fh:
        while True:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("cancelled")
            chunk = response.read(1024 * 512)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            now = time.time()
            if progress and now - last > 0.15:
                progress(name, done, total)
                last = now
    os.replace(part, dest)
    if progress:
        progress(name, os.path.getsize(dest), os.path.getsize(dest))


def download_model(size: str, root: str, progress: Optional[Progress] = None,
                   cancel=None, endpoint: Optional[str] = None) -> str:
    """Ensure the model exists; returns its directory. Safe to call repeatedly."""
    out = model_dir(root, size)
    if is_ready(out, size):
        return out
    os.makedirs(out, exist_ok=True)
    bases = [endpoint.rstrip("/")] if endpoint else list(DEFAULT_MIRRORS)
    last_error: Optional[Exception] = None
    for base in bases:
        try:
            for name in REQUIRED_FILES:
                url = f"{base}/Systran/faster-whisper-{size}/resolve/main/{name}"
                if progress:
                    progress(name, 0, 0)
                _download(url, os.path.join(out, name), name, progress, cancel)
            if is_ready(out, size):
                return out
            raise RuntimeError("下载后的模型文件不完整")
        except InterruptedError:
            raise
        except Exception as exc:  # noqa: BLE001 - try the next mirror
            last_error = exc
            continue
    raise RuntimeError(f"模型下载失败：{last_error}") from last_error
