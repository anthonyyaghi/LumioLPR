#!/usr/bin/env python3
"""End-to-end LumioLPR simulation — no camera, no ONNX models required.

Runs the REAL pipeline (motion gate, consensus, cooldown, plate store,
MQTT/HA discovery) against a synthetic driveway scene: cars drive through,
plates get "recognized" by a stubbed ALPR (with deliberate OCR noise), plates
are added via the same MQTT commands Home Assistant uses, and every MQTT
message is recorded and checked.

Use it two ways:
  - locally / CI: against a throwaway broker, as a pre-deploy regression test
  - on the Pi: against your real broker (--host) BEFORE connecting the
    camera — the LumioLPR device and a full fake recognition flow appear in
    Home Assistant, so you can wire up dashboards and blueprints early.

Usage: python scripts/simulate.py [--host 127.0.0.1] [--port 1883]
                                  [--username U --password P]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

FPS = 20.0
COOLDOWN = 10.0

# (start, end, plate or None) — the scripted driveway
SEGMENTS = [
    (0, 4, None),            # empty: motion gate must stay quiet
    (4, 9, "M123456"),       # known car (seeded in plates.yaml)
    (9, 13, None),
    (13, 18, "B98765"),      # unknown car -> unknown event
    (18, 24, None),          # B98765 gets added via MQTT while away
    (24, 29, "B98765"),      # returns after cooldown -> known event
    (29, 31, None),
]
DURATION = SEGMENTS[-1][1] + 1
# every 3rd OCR read is deliberately corrupted; conform() must fix it
OCR_NOISE = {"M123456": "M1234S6", "B98765": "B9876S"}


class Scene:
    """Shared state between the frame generator and the stubbed ALPR."""
    visible_plate: str | None = None
    car_pos: tuple[int, int] = (0, 0)
    reads: int = 0


def install_fake_alpr(scene: Scene) -> None:
    """Replace fast_alpr with a stub that mirrors its exact result shape."""

    class _NS:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class ALPR:
        def __init__(self, detector_model=None, ocr_model=None):
            pass

        def predict(self, frame):
            plate = scene.visible_plate
            if plate is None:
                return []
            scene.reads += 1
            text, conf = plate, 0.93
            if scene.reads % 3 == 0 and plate in OCR_NOISE:
                text, conf = OCR_NOISE[plate], 0.86
            x, y = scene.car_pos
            det = _NS(bounding_box=_NS(x1=x + 90, y1=y + 190, x2=x + 330, y2=y + 260),
                      confidence=0.9)
            return [_NS(detection=det, ocr=_NS(text=text, confidence=conf))]

    mod = types.ModuleType("fast_alpr")
    mod.ALPR = ALPR
    sys.modules["fast_alpr"] = mod


class FakeStream:
    """Drop-in for RTSPStream: renders the scripted scene in real time."""

    def __init__(self, scene: Scene):
        self._scene = scene
        self._t0: float | None = None

    def start(self):
        self._t0 = time.monotonic()
        return self

    def stop(self):
        pass

    def read(self, timeout: float = 1.0):
        import cv2
        time.sleep(1.0 / FPS)
        t = time.monotonic() - self._t0
        frame = np.full((720, 1280, 3), 45, dtype=np.uint8)
        plate = next((p for a, b, p in SEGMENTS if a <= t < b), None)
        if plate is not None:
            # triangle-wave x position: constant speed, bounces between edges
            p = (t * 260.0) % 800.0
            x = 220 + int(p if p < 400 else 800 - p)
            y = 300
            cv2.rectangle(frame, (x, y), (x + 420, y + 280), (185, 180, 175), -1)
            cv2.rectangle(frame, (x + 90, y + 190), (x + 330, y + 260), (250, 250, 250), -1)
            cv2.putText(frame, plate, (x + 100, y + 240), cv2.FONT_HERSHEY_SIMPLEX,
                        1.1, (10, 10, 10), 3, cv2.LINE_AA)
            self._scene.car_pos = (x, y)
        self._scene.visible_plate = plate
        return frame


def _node_id(base_topic: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9_-]", "_", base_topic) or "lumiolpr"


class Recorder:
    """Captures the MQTT messages the simulated pipeline produces.

    Subscriptions are scoped to the sim's own topics (safe on a busy real
    broker), and retained messages are skipped so leftovers from a previous
    run can't contaminate the checks."""

    def __init__(self, host, port, username, password, base_topic):
        import paho.mqtt.client as mqtt
        self.messages: list[tuple[float, str, bytes]] = []
        self._t0 = time.monotonic()
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                   client_id=f"{_node_id(base_topic)}-rec")
        if username:
            self._client.username_pw_set(username, password)

        def on_message(c, u, m):
            if not m.retain:
                self.messages.append((time.monotonic() - self._t0, m.topic, m.payload))

        self._client.on_message = on_message
        self._client.connect(host, port, keepalive=30)
        self._client.subscribe(f"{base_topic}/#")
        self._client.subscribe(f"homeassistant/+/{_node_id(base_topic)}/+/config")
        self._client.loop_start()

    def publish(self, topic, payload):
        self._client.publish(topic, payload)

    def stop(self):
        self._client.loop_stop()
        self._client.disconnect()

    def on(self, topic_suffix):
        return [(t, p) for t, topic, p in self.messages if topic.endswith(topic_suffix)]


_DISCOVERY_OBJECTS = [("event", "plate"), ("sensor", "last_plate"),
                      ("binary_sensor", "known_vehicle"), ("image", "last_capture"),
                      ("sensor", "known_plates"), ("text", "manage_plate"),
                      ("button", "add_plate"), ("button", "remove_plate")]


def cleanup(args) -> int:
    """Delete the sim's retained topics (discovery + state) from the broker,
    which also removes the sim device from Home Assistant."""
    import paho.mqtt.client as mqtt
    node = _node_id(args.base_topic)
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{node}-cleanup")
    if args.username:
        client.username_pw_set(args.username, args.password)
    client.connect(args.host, args.port)
    client.loop_start()
    topics = [f"homeassistant/{c}/{node}/{o}/config" for c, o in _DISCOVERY_OBJECTS]
    topics += [f"{args.base_topic}/{t}" for t in
               ("availability", "last_plate/state", "last_plate/attrs", "snapshot",
                "known_plates/state", "known_plates/attrs", "manage_plate/state")]
    for t in topics:
        client.publish(t, None, retain=True).wait_for_publish(5)
    client.loop_stop()
    client.disconnect()
    print(f"Cleared {len(topics)} retained topics; the sim device is gone from HA.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--username", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--base-topic", default="lumiolpr-sim",
                    help="kept separate from a real deployment's 'lumiolpr'")
    ap.add_argument("--cleanup", action="store_true",
                    help="remove the sim's retained topics/device from the broker and exit")
    args = ap.parse_args()
    if args.cleanup:
        return cleanup(args)

    scene = Scene()
    install_fake_alpr(scene)

    import lumiolpr.pipeline as pipeline_mod
    from lumiolpr.config import load_config
    from lumiolpr.pipeline import Pipeline
    pipeline_mod.RTSPStream = lambda url: FakeStream(scene)

    workdir = Path(tempfile.mkdtemp(prefix="lumiolpr-sim-"))
    (workdir / "plates.yaml").write_text("plates:\n  M123456:\n    owner: Anthony\n")
    (workdir / "config.yaml").write_text(f"""
camera: {{name: sim, rtsp_url: "sim://scripted-driveway", fps: {FPS}}}
motion: {{min_area: 0.005}}
recognition:
  min_confidence: 0.75
  consensus_frames: 3
  cooldown_seconds: {COOLDOWN}
  plate_format: "^[ABJMNSTZ]\\\\d{{1,7}}$"
mqtt:
  host: {args.host}
  port: {args.port}
  username: {args.username or 'null'}
  password: {args.password or 'null'}
  base_topic: {args.base_topic}
""")

    recorder = Recorder(args.host, args.port, args.username, args.password,
                        args.base_topic)
    pipeline = Pipeline(load_config(workdir / "config.yaml"))
    b = args.base_topic

    # While B98765 is out of view: add it the two ways HA does it.
    def mqtt_adds():
        recorder.publish(f"{b}/plates/command",
                         json.dumps({"action": "add", "plate": "B98765", "owner": "Guest"}))
        time.sleep(1.0)
        recorder.publish(f"{b}/manage_plate/set", "T11111:Test")
        time.sleep(0.5)
        recorder.publish(f"{b}/plates/add_button", "PRESS")

    threading.Timer(19.0, mqtt_adds).start()
    threading.Timer(DURATION, pipeline.stop).start()

    print(f"Running {DURATION:.0f}s simulation against {args.host}:{args.port} "
          f"(base topic '{b}') ...\n")
    pipeline.run()
    time.sleep(1.0)
    recorder.stop()

    # ---- report & checks ----------------------------------------------------
    failures: list[str] = []

    def check(cond, label):
        print(f"  {'PASS' if cond else 'FAIL'}  {label}")
        if not cond:
            failures.append(label)

    events = [(t, json.loads(p)) for t, p in recorder.on(f"{b}/event")]
    discovery = [(t, p) for t, topic, p in recorder.messages
                 if topic.startswith("homeassistant/") and topic.endswith("/config")]

    print("Recognition events:")
    for t, e in events:
        who = f"known ({e['owner']})" if e["known"] else "UNKNOWN"
        print(f"  t={t:5.1f}s  {e['plate']}  conf={e['confidence']:.2f}  {who}")

    print("\nChecks:")
    check(len(discovery) == 8, f"8 HA discovery configs published (got {len(discovery)})")
    check(all(json.loads(p).get("unique_id") for _, p in discovery),
          "discovery payloads are valid JSON with unique_ids")
    check(any(p == b"online" for _, p in recorder.on("/availability")),
          "availability 'online' (LWT topic)")
    check(len(events) == 3, f"exactly 3 recognition events (got {len(events)})")
    if len(events) == 3:
        (_, e1), (_, e2), (_, e3) = events
        check(e1["plate"] == "M123456" and e1["known"] and e1["owner"] == "Anthony",
              "event 1: M123456 known (Anthony), OCR noise conformed away")
        check(e2["plate"] == "B98765" and not e2["known"],
              "event 2: B98765 unknown")
        check(e3["plate"] == "B98765" and e3["known"] and e3["owner"] == "Guest",
              "event 3: B98765 known (Guest) after MQTT add + cooldown")
        check(events[2][0] - events[1][0] >= COOLDOWN,
              "cooldown respected between B98765 events")
    check(len(recorder.on("/known_vehicle")) == 2,
          "known_vehicle ON fired for the 2 known events only")
    snaps = recorder.on("/snapshot")
    check(len(snaps) == 3 and all(p[:2] == b"\xff\xd8" for _, p in snaps),
          "3 JPEG snapshots published")
    counts = [p.decode() for _, p in recorder.on("/known_plates/state")]
    check("1" in counts and counts[-1] == "3",
          f"known-plates sensor went 1 -> 3 (saw {counts})")
    final_plates = (workdir / "plates.yaml").read_text()
    check(all(p in final_plates for p in ("M123456", "B98765", "T11111")),
          "plates.yaml persisted all 3 plates (command, text+button, seed)")
    check("Guest" in final_plates and "Test" in final_plates,
          "owners persisted correctly")

    total = len(recorder.messages)
    print(f"\n{total} MQTT messages recorded; workdir: {workdir}")
    if failures:
        print(f"\nSIMULATION FAILED ({len(failures)} checks):")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("\nSIMULATION PASSED — pipeline, plate management and HA wiring all behave.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
