import numpy as np

from lumiolpr.config import MotionConfig
from lumiolpr.motion import MotionGate


def frame_with_square(x: int, y: int, size: int = 120) -> np.ndarray:
    frame = np.full((720, 1280, 3), 40, dtype=np.uint8)
    frame[y:y + size, x:x + size] = 220
    return frame


def settle(gate: MotionGate, frame: np.ndarray, n: int = 40) -> None:
    for _ in range(n):
        gate.process(frame)


def test_static_scene_is_quiet():
    gate = MotionGate(MotionConfig())
    frame = frame_with_square(100, 100)
    settle(gate, frame)
    assert gate.process(frame) is False


def test_motion_in_roi_triggers():
    # ROI covers the left half of the frame
    cfg = MotionConfig(roi=[[0.0, 0.0], [0.5, 0.0], [0.5, 1.0], [0.0, 1.0]])
    gate = MotionGate(cfg)
    settle(gate, frame_with_square(100, 300))
    assert gate.process(frame_with_square(300, 300)) is True


def test_motion_outside_roi_ignored():
    cfg = MotionConfig(roi=[[0.0, 0.0], [0.4, 0.0], [0.4, 1.0], [0.0, 1.0]])
    gate = MotionGate(cfg)
    settle(gate, frame_with_square(800, 300))
    assert gate.process(frame_with_square(1000, 300)) is False
