"""Known-plates store: hot-reloaded YAML file, MQTT-editable, fuzzy matching."""

from __future__ import annotations

import logging
import os
import re
import threading
from datetime import date
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

# Visually-confusable character maps used to conform an OCR read to the
# expected plate format (letters at the head, digits at the tail).
_LETTER_TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "Z": "2",
                    "S": "5", "G": "6", "B": "8"}
_DIGIT_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "5": "S", "6": "G", "8": "B"}


class InvalidPlate(Exception):
    pass


def normalize(text: str) -> str:
    """Uppercase and strip everything that isn't A-Z or 0-9."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def conform(text: str, pattern: str | None) -> str:
    """Try to make an OCR read match the configured plate format by swapping
    visually-confusable characters (O<->0, I<->1, ...). Tries every head/tail
    split, forcing letters in the head and digits in the tail. Returns the
    first candidate that matches, or the input unchanged."""
    if not pattern or re.fullmatch(pattern, text):
        return text
    for split in range(len(text) + 1):
        head = "".join(_DIGIT_TO_LETTER.get(c, c) for c in text[:split])
        tail = "".join(_LETTER_TO_DIGIT.get(c, c) for c in text[split:])
        candidate = head + tail
        if re.fullmatch(pattern, candidate):
            return candidate
    return text


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


class PlateStore:
    """Owns plates.yaml. Thread-safe; safe to hand-edit the file while running
    (mtime is polled and the file hot-reloaded). Writes are atomic."""

    def __init__(self, path: str | Path, fuzzy_distance: int = 1):
        self._path = Path(path)
        self._fuzzy = fuzzy_distance
        self._lock = threading.Lock()
        self._plates: dict[str, dict] = {}
        self._mtime_ns: int | None = None
        self.load()

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> None:
        with self._lock:
            self._load_locked()

    def _load_locked(self) -> None:
        if not self._path.is_file():
            self._plates = {}
            self._mtime_ns = None
            return
        with open(self._path) as f:
            raw = yaml.safe_load(f) or {}
        plates = raw.get("plates") or {}
        parsed: dict[str, dict] = {}
        for plate, info in plates.items():
            key = normalize(str(plate))
            if not key:
                continue
            if isinstance(info, str):
                info = {"owner": info}
            parsed[key] = {"owner": str(info.get("owner", "Unknown")),
                           "added": str(info.get("added", ""))}
        self._plates = parsed
        self._mtime_ns = self._path.stat().st_mtime_ns

    def reload_if_changed(self) -> bool:
        """Reload when the file changed on disk. Returns True if reloaded."""
        with self._lock:
            try:
                mtime = self._path.stat().st_mtime_ns
            except FileNotFoundError:
                mtime = None
            if mtime == self._mtime_ns:
                return False
            log.info("plates file changed on disk, reloading")
            self._load_locked()
            return True

    def _save_locked(self) -> None:
        data = {"plates": {p: dict(info) for p, info in sorted(self._plates.items())}}
        tmp = self._path.with_suffix(".tmp")
        with open(tmp, "w") as f:
            yaml.safe_dump(data, f, default_flow_style=False, sort_keys=False)
        os.replace(tmp, self._path)
        self._mtime_ns = self._path.stat().st_mtime_ns

    def add(self, plate: str, owner: str = "Unknown") -> str:
        key = normalize(plate)
        if not 2 <= len(key) <= 10:
            raise InvalidPlate(f"'{plate}' does not look like a plate (2-10 alphanumerics)")
        with self._lock:
            self._plates[key] = {"owner": owner.strip() or "Unknown",
                                 "added": date.today().isoformat()}
            self._save_locked()
        log.info("added known plate %s (%s)", key, owner)
        return key

    def remove(self, plate: str) -> bool:
        key = normalize(plate)
        with self._lock:
            if key not in self._plates:
                return False
            del self._plates[key]
            self._save_locked()
        log.info("removed known plate %s", key)
        return True

    def all(self) -> dict[str, dict]:
        with self._lock:
            return {p: dict(info) for p, info in self._plates.items()}

    def match(self, text: str) -> tuple[str, str] | None:
        """Match a recognized string against known plates, tolerating
        `fuzzy_distance` character errors. Returns (canonical_plate, owner)."""
        key = normalize(text)
        if not key:
            return None
        with self._lock:
            if key in self._plates:
                return key, self._plates[key]["owner"]
            best: tuple[str, str] | None = None
            best_d = self._fuzzy + 1
            for plate, info in self._plates.items():
                if abs(len(plate) - len(key)) > self._fuzzy:
                    continue
                d = levenshtein(plate, key)
                if d < best_d:
                    best_d = d
                    best = (plate, info["owner"])
            return best if best_d <= self._fuzzy else None
