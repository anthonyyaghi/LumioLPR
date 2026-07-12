"""RTSP ingest: background reader thread, latest-frame semantics, auto-reconnect."""

from __future__ import annotations

import logging
import os
import threading
import time

import cv2
import numpy as np

log = logging.getLogger(__name__)

# TCP transport avoids UDP packet-loss artifacts that corrupt frames and
# confuse both the motion gate and the detector.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")


class RTSPStream:
    """Continuously grabs frames on a background thread, keeping only the most
    recent one. The pipeline consumes at its own pace; stale frames are
    dropped rather than queued so recognition never lags behind reality."""

    def __init__(self, url: str, reconnect_max_backoff: float = 30.0):
        self._url = url
        self._max_backoff = reconnect_max_backoff
        self._lock = threading.Condition()
        self._frame: np.ndarray | None = None
        self._seq = 0
        self._last_read_seq = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="rtsp-reader")

    def start(self) -> "RTSPStream":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._lock.notify_all()
        self._thread.join(timeout=5)

    def read(self, timeout: float = 1.0) -> np.ndarray | None:
        """Return a frame not returned before, or None on timeout."""
        deadline = time.monotonic() + timeout
        with self._lock:
            while self._seq == self._last_read_seq and not self._stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not self._lock.wait(remaining):
                    return None
            if self._frame is None:
                return None
            self._last_read_seq = self._seq
            return self._frame

    def _run(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            cap = cv2.VideoCapture(self._url, cv2.CAP_FFMPEG)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if not cap.isOpened():
                cap.release()
                log.warning("cannot open RTSP stream, retrying in %.0fs", backoff)
                if self._stop.wait(backoff):
                    break
                backoff = min(backoff * 2, self._max_backoff)
                continue
            log.info("RTSP stream connected")
            backoff = 2.0
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    log.warning("RTSP stream dropped, reconnecting")
                    break
                with self._lock:
                    self._frame = frame
                    self._seq += 1
                    self._lock.notify_all()
            cap.release()
