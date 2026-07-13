"""ROI motion gate: keeps the neural nets asleep until something moves."""

from __future__ import annotations

import cv2
import numpy as np

from .config import MotionConfig

# Motion analysis runs on a small grayscale copy; full resolution adds
# nothing for "is something moving in the driveway".
_PROC_WIDTH = 320


class MotionGate:
    def __init__(self, cfg: MotionConfig):
        self._cfg = cfg
        self._bg: np.ndarray | None = None
        self._mask: np.ndarray | None = None
        self._mask_area = 0

    def _build_mask(self, shape: tuple[int, int]) -> None:
        h, w = shape
        mask = np.zeros((h, w), dtype=np.uint8)
        if self._cfg.roi:
            pts = np.array([[int(x * w), int(y * h)] for x, y in self._cfg.roi],
                           dtype=np.int32)
            cv2.fillPoly(mask, [pts], 255)
        else:
            mask[:] = 255
        self._mask = mask
        self._mask_area = max(int(cv2.countNonZero(mask)), 1)

    def process(self, frame: np.ndarray) -> bool:
        """Feed one frame; returns True when motion is active in the ROI."""
        scale = _PROC_WIDTH / frame.shape[1]
        small = cv2.resize(frame, (_PROC_WIDTH, max(int(frame.shape[0] * scale), 1)))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (7, 7), 0)

        if self._mask is None or self._mask.shape != gray.shape:
            self._build_mask(gray.shape)
            self._bg = None
        if self._bg is None:
            self._bg = gray.astype(np.float32)
            return False

        diff = cv2.absdiff(gray, cv2.convertScaleAbs(self._bg))
        cv2.accumulateWeighted(gray, self._bg, 0.05)
        _, changed = cv2.threshold(diff, self._cfg.delta_threshold, 255, cv2.THRESH_BINARY)
        changed = cv2.bitwise_and(changed, self._mask)
        return cv2.countNonZero(changed) / self._mask_area >= self._cfg.min_area
