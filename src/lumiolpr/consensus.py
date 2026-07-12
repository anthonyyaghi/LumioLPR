"""Multi-frame voting so one glitchy OCR read never opens the gate,
plus per-plate cooldown so a parked car doesn't re-fire forever."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass


@dataclass
class ConsensusHit:
    plate: str
    confidence: float  # mean confidence across the agreeing reads


class ConsensusTracker:
    def __init__(self, frames_required: int, min_confidence: float,
                 cooldown_seconds: float, window_seconds: float = 10.0):
        self._required = frames_required
        self._min_conf = min_confidence
        self._cooldown = cooldown_seconds
        self._window_s = window_seconds
        self._window: deque[tuple[float, str, float]] = deque()
        self._last_emit: dict[str, float] = {}

    def feed(self, plate: str, confidence: float,
             now: float | None = None) -> ConsensusHit | None:
        now = time.monotonic() if now is None else now
        while self._window and now - self._window[0][0] > self._window_s:
            self._window.popleft()
        self._window.append((now, plate, confidence))

        confs = [c for _, p, c in self._window if p == plate]
        if len(confs) < self._required:
            return None
        mean_conf = sum(confs) / len(confs)
        if mean_conf < self._min_conf:
            return None
        last = self._last_emit.get(plate)
        if last is not None and now - last < self._cooldown:
            return None

        self._last_emit[plate] = now
        self._window = deque(r for r in self._window if r[1] != plate)
        return ConsensusHit(plate=plate, confidence=mean_conf)

    def clear_window(self) -> None:
        """Forget in-flight votes (e.g. when motion ends); cooldowns persist."""
        self._window.clear()
