"""Thin wrapper around fast-alpr (plate detection + OCR, both ONNX on CPU)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import cv2
import numpy as np

log = logging.getLogger(__name__)


@dataclass
class PlateReading:
    text: str
    confidence: float
    bbox: tuple[int, int, int, int]  # x1, y1, x2, y2


class Recognizer:
    def __init__(self, detector_model: str, ocr_model: str):
        try:
            from fast_alpr import ALPR
        except ImportError as e:
            raise RuntimeError(
                "fast-alpr (with its ONNX backend) is not installed; "
                "run: pip install 'fast-alpr[onnx]'") from e
        log.info("loading models (first run downloads them): detector=%s ocr=%s",
                 detector_model, ocr_model)
        self._alpr = ALPR(detector_model=detector_model, ocr_model=ocr_model)
        log.info("models loaded")

    def recognize(self, frame: np.ndarray) -> list[PlateReading]:
        readings = []
        for result in self._alpr.predict(frame):
            ocr = result.ocr
            if ocr is None or not ocr.text:
                continue
            bb = result.detection.bounding_box
            conf = ocr.confidence
            if isinstance(conf, (list, tuple)):  # some models report per-char
                conf = float(sum(conf) / len(conf)) if conf else 0.0
            readings.append(PlateReading(
                text=ocr.text,
                confidence=float(conf),
                bbox=(int(bb.x1), int(bb.y1), int(bb.x2), int(bb.y2)),
            ))
        return readings


def annotate(frame: np.ndarray, reading: PlateReading, label: str) -> bytes:
    """Draw the detection on a copy of the frame and return JPEG bytes."""
    img = frame.copy()
    x1, y1, x2, y2 = reading.bbox
    cv2.rectangle(img, (x1, y1), (x2, y2), (0, 220, 0), 2)
    cv2.putText(img, label, (x1, max(y1 - 8, 16)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 220, 0), 2, cv2.LINE_AA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else b""
