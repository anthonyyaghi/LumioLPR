"""Configuration loading with ${ENV_VAR} interpolation and validation."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml


class ConfigError(Exception):
    pass


_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _interpolate(value):
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            var = m.group(1)
            val = os.environ.get(var)
            if val is None:
                raise ConfigError(f"environment variable '{var}' referenced in config is not set")
            return val

        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    return value


@dataclass
class CameraConfig:
    name: str = "camera"
    rtsp_url: str = ""
    fps: float = 5.0


@dataclass
class MotionConfig:
    # Polygon of normalized (x, y) points; empty means the whole frame.
    roi: list = field(default_factory=list)
    # Fraction of the ROI that must change to count as motion.
    min_area: float = 0.01
    # Per-pixel intensity delta considered a change.
    delta_threshold: int = 25
    # Keep recognizing this long after the last motion frame.
    linger_seconds: float = 2.0


@dataclass
class RecognitionConfig:
    min_confidence: float = 0.75
    consensus_frames: int = 3
    cooldown_seconds: float = 120.0
    # Full-match regex; None accepts any plausible plate string.
    plate_format: str | None = None
    fuzzy_match_distance: int = 1
    detector_model: str = "yolo-v9-t-384-license-plate-end2end"
    ocr_model: str = "cct-xs-v2-global-model"


@dataclass
class MqttConfig:
    host: str = "localhost"
    port: int = 1883
    username: str | None = None
    password: str | None = None
    base_topic: str = "lumiolpr"
    discovery_prefix: str = "homeassistant"


@dataclass
class AppConfig:
    camera: CameraConfig
    motion: MotionConfig
    recognition: RecognitionConfig
    mqtt: MqttConfig
    plates_file: Path = Path("plates.yaml")


def _build(cls, data: dict, section: str):
    valid = {f for f in cls.__dataclass_fields__}
    unknown = set(data) - valid
    if unknown:
        raise ConfigError(f"unknown option(s) in '{section}': {', '.join(sorted(unknown))}")
    return cls(**data)


def load_config(path: str | Path) -> AppConfig:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    with open(path) as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ConfigError("top level of config must be a mapping")
    raw = _interpolate(raw)

    camera = _build(CameraConfig, raw.get("camera", {}), "camera")
    motion = _build(MotionConfig, raw.get("motion", {}), "motion")
    recognition = _build(RecognitionConfig, raw.get("recognition", {}), "recognition")
    mqtt = _build(MqttConfig, raw.get("mqtt", {}), "mqtt")

    if not camera.rtsp_url:
        raise ConfigError("camera.rtsp_url is required")
    if camera.fps <= 0:
        raise ConfigError("camera.fps must be > 0")
    if motion.roi and len(motion.roi) < 3:
        raise ConfigError("motion.roi must have at least 3 points")
    for pt in motion.roi:
        if (not isinstance(pt, (list, tuple)) or len(pt) != 2
                or not all(0.0 <= float(c) <= 1.0 for c in pt)):
            raise ConfigError("motion.roi points must be [x, y] pairs normalized to 0..1")
    if recognition.plate_format:
        try:
            re.compile(recognition.plate_format)
        except re.error as e:
            raise ConfigError(f"recognition.plate_format is not a valid regex: {e}") from e
    if recognition.consensus_frames < 1:
        raise ConfigError("recognition.consensus_frames must be >= 1")

    plates_file = Path(raw.get("plates_file", "plates.yaml"))
    if not plates_file.is_absolute():
        plates_file = path.parent / plates_file

    return AppConfig(camera=camera, motion=motion, recognition=recognition,
                     mqtt=mqtt, plates_file=plates_file)
