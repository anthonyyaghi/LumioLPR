"""Pipeline orchestration: stream -> motion gate -> recognize -> consensus -> HA."""

from __future__ import annotations

import logging
import re
import threading
import time

from .config import AppConfig
from .consensus import ConsensusTracker
from .ha_mqtt import HaMqtt
from .motion import MotionGate
from .plates import PlateStore, conform, normalize
from .recognizer import PlateReading, Recognizer, annotate
from .stream import RTSPStream

log = logging.getLogger(__name__)

_MIN_PLATE_LEN = 3
_PLATES_POLL_SECONDS = 2.0


class Pipeline:
    def __init__(self, cfg: AppConfig):
        self._cfg = cfg
        self._stop = threading.Event()
        self._store = PlateStore(cfg.plates_file, cfg.recognition.fuzzy_match_distance)
        self._recognizer = Recognizer(cfg.recognition.detector_model,
                                      cfg.recognition.ocr_model)
        self._motion = MotionGate(cfg.motion)
        self._consensus = ConsensusTracker(cfg.recognition.consensus_frames,
                                           cfg.recognition.min_confidence,
                                           cfg.recognition.cooldown_seconds)
        self._mqtt = HaMqtt(cfg.mqtt, self._store, cfg.camera.name)
        self._stream = RTSPStream(cfg.camera.rtsp_url)

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        cfg = self._cfg
        self._mqtt.start()
        self._stream.start()
        interval = 1.0 / cfg.camera.fps
        last_motion = 0.0
        last_plates_poll = 0.0
        was_active = False
        log.info("pipeline running (camera '%s', %s fps target)",
                 cfg.camera.name, cfg.camera.fps)
        try:
            while not self._stop.is_set():
                started = time.monotonic()
                frame = self._stream.read(timeout=interval)
                if frame is None:
                    continue

                if started - last_plates_poll >= _PLATES_POLL_SECONDS:
                    last_plates_poll = started
                    if self._store.reload_if_changed():
                        self._mqtt.publish_plates()

                if self._motion.process(frame):
                    last_motion = started
                active = started - last_motion <= cfg.motion.linger_seconds
                if active:
                    self._process_frame(frame)
                elif was_active:
                    self._consensus.clear_window()
                was_active = active

                elapsed = time.monotonic() - started
                if elapsed < interval:
                    self._stop.wait(interval - elapsed)
        finally:
            self._stream.stop()
            self._mqtt.stop()
            log.info("pipeline stopped")

    def _process_frame(self, frame) -> None:
        try:
            readings = self._recognizer.recognize(frame)
        except Exception:
            log.exception("recognition failed on frame")
            return
        pattern = self._cfg.recognition.plate_format
        for reading in readings:
            plate = conform(normalize(reading.text), pattern)
            if len(plate) < _MIN_PLATE_LEN:
                continue
            # Keep reads that fit the configured format, plus anything that
            # (fuzzily) matches a known plate — so a known foreign-format
            # car still opens the gate.
            match = self._store.match(plate)
            if pattern and not re.fullmatch(pattern, plate) and match is None:
                log.debug("dropping read %r (does not fit plate_format)", plate)
                continue
            hit = self._consensus.feed(plate, reading.confidence)
            if hit is None:
                continue
            match = self._store.match(hit.plate)
            label = hit.plate if match is None else f"{hit.plate} ({match[1]})"
            self._mqtt.publish_recognition(
                plate=hit.plate,
                confidence=hit.confidence,
                known=match is not None,
                owner=match[1] if match else None,
                matched_plate=match[0] if match else None,
                snapshot_jpeg=annotate(frame, reading, label),
            )
