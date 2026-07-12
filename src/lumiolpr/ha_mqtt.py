"""Home Assistant integration over MQTT Discovery.

Publishes: recognition events, last-plate sensor, known-vehicle binary
sensor, snapshot image, known-plates sensor. Subscribes to plate-management
commands (text entity + buttons, and a JSON command topic for automations).
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from . import __version__
from .config import MqttConfig
from .plates import InvalidPlate, PlateStore

log = logging.getLogger(__name__)


class HaMqtt:
    def __init__(self, cfg: MqttConfig, store: PlateStore, camera_name: str):
        self._cfg = cfg
        self._store = store
        self._camera = camera_name
        self._base = cfg.base_topic
        # Everything identity-related derives from the base topic so that a
        # second instance (e.g. the simulator) never collides with a live
        # deployment on the same broker.
        self._node = re.sub(r"[^A-Za-z0-9_-]", "_", cfg.base_topic) or "lumiolpr"
        self._avail_topic = f"{self._base}/availability"
        self._pending_text = ""
        self._lock = threading.Lock()

        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                   client_id=self._node, protocol=mqtt.MQTTv311)
        if cfg.username:
            self._client.username_pw_set(cfg.username, cfg.password)
        self._client.will_set(self._avail_topic, "offline", retain=True)
        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        self._client.connect_async(self._cfg.host, self._cfg.port, keepalive=60)
        self._client.loop_start()

    def stop(self) -> None:
        self._client.publish(self._avail_topic, "offline", retain=True)
        self._client.loop_stop()
        self._client.disconnect()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            log.warning("MQTT connect failed: %s", reason_code)
            return
        log.info("MQTT connected to %s:%s", self._cfg.host, self._cfg.port)
        for topic in ("manage_plate/set", "plates/add_button",
                      "plates/remove_button", "plates/command"):
            client.subscribe(f"{self._base}/{topic}")
        self._publish_discovery()
        client.publish(self._avail_topic, "online", retain=True)
        client.publish(f"{self._base}/manage_plate/state", "", retain=True)
        self.publish_plates()

    # -- discovery -----------------------------------------------------------

    def _device(self) -> dict:
        name = "LumioLPR" if self._node == "lumiolpr" else f"LumioLPR ({self._node})"
        return {"identifiers": [self._node], "name": name,
                "manufacturer": "LumioLPR", "model": "Raspberry Pi LPR",
                "sw_version": __version__}

    def _disc(self, component: str, object_id: str, payload: dict) -> None:
        payload.update({
            "unique_id": f"{self._node}_{object_id}",
            "availability_topic": self._avail_topic,
            "device": self._device(),
        })
        topic = f"{self._cfg.discovery_prefix}/{component}/{self._node}/{object_id}/config"
        self._client.publish(topic, json.dumps(payload), retain=True)

    def _publish_discovery(self) -> None:
        b = self._base
        self._disc("event", "plate", {
            "name": "Plate",
            "state_topic": f"{b}/event",
            "event_types": ["recognized"],
            "icon": "mdi:car-search",
        })
        self._disc("sensor", "last_plate", {
            "name": "Last plate",
            "state_topic": f"{b}/last_plate/state",
            "json_attributes_topic": f"{b}/last_plate/attrs",
            "icon": "mdi:car",
        })
        self._disc("binary_sensor", "known_vehicle", {
            "name": "Known vehicle",
            "state_topic": f"{b}/known_vehicle",
            "device_class": "occupancy",
            "off_delay": 30,
        })
        self._disc("image", "last_capture", {
            "name": "Last capture",
            "image_topic": f"{b}/snapshot",
            "content_type": "image/jpeg",
        })
        self._disc("sensor", "known_plates", {
            "name": "Known plates",
            "state_topic": f"{b}/known_plates/state",
            "json_attributes_topic": f"{b}/known_plates/attrs",
            "unit_of_measurement": "plates",
            "icon": "mdi:car-multiple",
        })
        self._disc("text", "manage_plate", {
            "name": "Manage plate (PLATE or PLATE:Owner)",
            "command_topic": f"{b}/manage_plate/set",
            "state_topic": f"{b}/manage_plate/state",
            "icon": "mdi:form-textbox",
        })
        self._disc("button", "add_plate", {
            "name": "Add plate",
            "command_topic": f"{b}/plates/add_button",
            "icon": "mdi:car-plus",
        })
        self._disc("button", "remove_plate", {
            "name": "Remove plate",
            "command_topic": f"{b}/plates/remove_button",
            "icon": "mdi:car-remove",
        })

    # -- publishing ----------------------------------------------------------

    def publish_recognition(self, plate: str, confidence: float, known: bool,
                            owner: str | None, matched_plate: str | None,
                            snapshot_jpeg: bytes) -> None:
        payload = {
            "plate": plate,
            "confidence": round(confidence, 3),
            "known": known,
            "owner": owner,
            "matched_plate": matched_plate,
            "camera": self._camera,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        self._client.publish(f"{self._base}/event",
                             json.dumps({"event_type": "recognized", **payload}))
        self._client.publish(f"{self._base}/last_plate/state", plate, retain=True)
        self._client.publish(f"{self._base}/last_plate/attrs",
                             json.dumps(payload), retain=True)
        if known:
            self._client.publish(f"{self._base}/known_vehicle", "ON")
        if snapshot_jpeg:
            self._client.publish(f"{self._base}/snapshot", snapshot_jpeg, retain=True)
        log.info("recognized %s (conf %.2f, %s)", plate, confidence,
                 f"known: {owner}" if known else "unknown")

    def publish_plates(self) -> None:
        plates = self._store.all()
        self._client.publish(f"{self._base}/known_plates/state",
                             str(len(plates)), retain=True)
        attrs = {"plates": {p: info["owner"] for p, info in sorted(plates.items())}}
        self._client.publish(f"{self._base}/known_plates/attrs",
                             json.dumps(attrs), retain=True)

    # -- command handling ----------------------------------------------------

    def _on_message(self, client, userdata, msg) -> None:
        try:
            self._handle(msg.topic, msg.payload.decode("utf-8", "replace").strip())
        except Exception:
            log.exception("error handling MQTT message on %s", msg.topic)

    def _handle(self, topic: str, payload: str) -> None:
        b = self._base
        if topic == f"{b}/manage_plate/set":
            with self._lock:
                self._pending_text = payload
            self._client.publish(f"{b}/manage_plate/state", payload, retain=True)
        elif topic == f"{b}/plates/add_button":
            with self._lock:
                text = self._pending_text
            plate, _, owner = text.replace("=", ":").partition(":")
            self._apply("add", plate, owner or "Unknown")
        elif topic == f"{b}/plates/remove_button":
            with self._lock:
                text = self._pending_text
            plate = text.replace("=", ":").partition(":")[0]
            self._apply("remove", plate, "")
        elif topic == f"{b}/plates/command":
            try:
                cmd = json.loads(payload)
            except json.JSONDecodeError:
                log.warning("plates/command payload is not JSON: %r", payload)
                return
            self._apply(str(cmd.get("action", "")), str(cmd.get("plate", "")),
                        str(cmd.get("owner", "Unknown")))

    def _apply(self, action: str, plate: str, owner: str) -> None:
        feedback = ""
        try:
            if action == "add":
                added = self._store.add(plate, owner)
                log.info("plate %s added via MQTT", added)
            elif action == "remove":
                if not self._store.remove(plate):
                    feedback = f"not found: {plate}"
            else:
                feedback = f"unknown action: {action}"
                log.warning("unknown plates/command action %r", action)
        except InvalidPlate as e:
            feedback = str(e)
            log.warning("rejected plate command: %s", e)
        with self._lock:
            self._pending_text = ""
        self._client.publish(f"{self._base}/manage_plate/state", feedback, retain=True)
        self.publish_plates()
