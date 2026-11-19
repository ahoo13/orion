"""Local OCR (RapidOCR / ONNX Runtime; free, offline, no account or paid service).

Optional dependency: pip install -r requirements-ocr.txt  (or install.ps1 -WithOcr).
"""
from __future__ import annotations

import io
import threading

from .parse import OcrLine

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 25_000_000
_engine = None
_lock = threading.Lock()


class OcrUnavailable(RuntimeError):
    pass


class BadImage(ValueError):
    pass


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _get():
    global _engine
    with _lock:
        if _engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as e:
                raise OcrUnavailable("Screenshot OCR is not installed. Run install.ps1 -WithOcr "
                                     "(or pip install -r requirements-ocr.txt). Manual entry still works.") from e
            _engine = RapidOCR()
        return _engine


def load_image(data: bytes):
    """Decode and sanity-check an uploaded screenshot; returns an RGB numpy array."""
    if not data:
        raise BadImage("empty upload")
    if len(data) > MAX_BYTES:
        raise BadImage("image larger than 8 MB")
    try:
        from PIL import Image
        import numpy as np
    except ImportError as e:
        raise OcrUnavailable("Pillow/numpy missing - install the OCR requirements") from e
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in ("PNG", "JPEG", "WEBP", "BMP"):
            raise BadImage("unsupported image type (use PNG, JPG, WEBP or BMP)")
        if img.width * img.height > MAX_PIXELS:
            raise BadImage("image has too many pixels")
        img = img.convert("RGB")
    except BadImage:
        raise
    except Exception as e:  # noqa: BLE001
        raise BadImage("could not read the image") from e
    return np.asarray(img)


def recognise(data: bytes) -> list[OcrLine]:
    arr = load_image(data)
    engine = _get()
    with _lock:  # the ONNX session is not guaranteed thread-safe
        result, _ = engine(arr)
    lines = []
    for box, text, score in result or []:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        lines.append(OcrLine(text=str(text), box=(min(xs), min(ys), max(xs), max(ys)), score=float(score)))
    return lines
