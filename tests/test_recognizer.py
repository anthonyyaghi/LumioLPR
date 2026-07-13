"""Verify the Recognizer wrapper against fast-alpr's result shapes without
running the actual ONNX models (stubbed ALPR)."""

import sys
import types
from dataclasses import dataclass

import numpy as np
import pytest


@dataclass
class _BBox:
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass
class _Detection:
    bounding_box: _BBox
    confidence: float = 0.9


@dataclass
class _Ocr:
    text: str
    confidence: object


@dataclass
class _Result:
    detection: _Detection
    ocr: object


class _FakeALPR:
    def __init__(self, detector_model=None, ocr_model=None):
        pass

    def predict(self, frame):
        return [
            _Result(_Detection(_BBox(10.2, 20.7, 110.0, 60.0)), _Ocr("M123456", 0.93)),
            # per-character confidence variant some OCR models return
            _Result(_Detection(_BBox(0, 0, 50, 20)), _Ocr("B98765", [0.9, 0.8, 1.0])),
            # detections fast-alpr could not OCR must be skipped
            _Result(_Detection(_BBox(0, 0, 5, 5)), None),
            _Result(_Detection(_BBox(0, 0, 5, 5)), _Ocr("", 0.9)),
        ]


@pytest.fixture
def recognizer(monkeypatch):
    fake = types.ModuleType("fast_alpr")
    fake.ALPR = _FakeALPR
    monkeypatch.setitem(sys.modules, "fast_alpr", fake)
    from lumiolpr.recognizer import Recognizer
    return Recognizer("det-model", "ocr-model")


def test_wrapper_maps_results(recognizer):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    readings = recognizer.recognize(frame)
    assert len(readings) == 2
    assert readings[0].text == "M123456"
    assert readings[0].confidence == pytest.approx(0.93)
    assert readings[0].bbox == (10, 20, 110, 60)
    # per-char confidences are averaged
    assert readings[1].confidence == pytest.approx(0.9)


def test_annotate_produces_jpeg(recognizer):
    from lumiolpr.recognizer import annotate
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    reading = recognizer.recognize(frame)[0]
    jpeg = annotate(frame, reading, "M123456 (Anthony)")
    assert jpeg[:2] == b"\xff\xd8"  # JPEG magic
