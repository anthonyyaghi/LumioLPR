# LumioLPR — Design

Lightweight license plate recognition for Raspberry Pi 5 (8GB), integrated with
Home Assistant. Primary use case: gate/garage automation on known plates, with
the Pi 5 shared between Home Assistant and this service.

## Requirements & constraints

- **Hardware**: Raspberry Pi 5, 8GB RAM, shared with Home Assistant (+ Mosquitto).
- **Camera**: RTSP IP camera watching the driveway/gate approach.
- **Latency**: plate visible → HA event in under ~2–3s (gate automation).
- **Resource budget**: near-idle when nothing is happening; ≤ ~1.5 CPU cores and
  a few hundred MB RAM during recognition events. HA must stay responsive.
- **Pi 5 note**: no H.264 hardware decode — always consume the camera's
  **substream** (~720p @ 5–10 fps), never the 4K mainstream, for continuous
  processing. Optionally snapshot the mainstream at detection time if OCR needs
  more pixels.

## Architecture

A single Python service (Docker container or systemd unit):

```
RTSP substream (720p @ ~5fps)
   │
   ▼
[1] Motion gate — frame differencing on a downscaled grayscale ROI.
   │  The neural nets only run while there is activity in the zone.
   ▼
[2] Plate detection — pretrained YOLOv9-tiny plate model (open-image-models),
   │  ONNX Runtime, ~384px input. ~50–150ms/frame on Pi 5 CPU.
   ▼
[3] OCR — fast-plate-ocr (tiny CNN, ONNX), ~5ms per plate crop.
   ▼
[4] Consensus & post-processing
   │  - vote plate string across N consecutive reads (default 3)
   │  - confidence threshold
   │  - region-aware normalization (O↔0, I↔1, …)
   │  - known-plate fuzzy match (Levenshtein ≤ 1, configurable)
   │  - per-plate cooldown so the same car doesn't re-fire for X minutes
   ▼
[5] MQTT publisher — HA MQTT Discovery, LWT availability, JPEG snapshot.
```

Stages 2–3 come from [`fast-alpr`](https://github.com/ankandrew/fast-alpr)
(which packages [`open-image-models`](https://github.com/ankandrew/open-image-models)
detection + [`fast-plate-ocr`](https://github.com/ankandrew/fast-plate-ocr)).
LumioLPR's own value is stages 1, 4, 5 and the operational glue: gating,
consensus, known-plate logic, HA integration, reconnect handling, packaging.

## Home Assistant integration (MQTT Discovery)

Entities are auto-created — no YAML on the HA side:

| Entity | Purpose |
|---|---|
| `event.lumiolpr_plate` | Fires on every recognition; payload: plate, confidence, known, owner |
| `sensor.lumiolpr_last_plate` | Last plate seen, attributes: confidence, camera, owner, timestamp |
| `binary_sensor.lumiolpr_known_vehicle` | On when a known plate was just seen (auto-off after cooldown) |
| `image.lumiolpr_last_capture` | Snapshot of the detection, usable in notifications |

Plus an availability topic (MQTT LWT) so entities show *unavailable* if the
service dies.

## Configuration

Two files, because they change at different rhythms:

- **`config.yaml`** — static service settings, read at startup. Secrets
  (RTSP/MQTT credentials) can be injected via `${ENV_VAR}` references so the
  file is safe to commit/share.
- **`plates.yaml`** — the known-plates list. Owned by the service but
  hand-editable; watched for changes and hot-reloaded, so adding a plate never
  requires a restart. Service writes are atomic (temp file + rename) so manual
  edits and MQTT-driven edits don't corrupt each other.

```yaml
# config.yaml
camera:
  name: driveway
  rtsp_url: rtsp://${CAM_USER}:${CAM_PASS}@192.168.1.50:554/h264Preview_01_sub
  fps: 5

motion:
  roi: [[0.1, 0.4], [0.9, 0.4], [0.9, 1.0], [0.1, 1.0]]  # normalized polygon
  min_area: 0.01

recognition:
  min_confidence: 0.75
  consensus_frames: 3
  cooldown_seconds: 120
  plate_format: "^[ABJMNSTZ]\\d{1,7}$"   # Lebanon: region letter + up to 7 digits
  fuzzy_match_distance: 1                 # tolerate 1 OCR character error

mqtt:
  host: mosquitto
  port: 1883
  username: lumiolpr
  password: ${MQTT_PASS}
  base_topic: lumiolpr
```

```yaml
# plates.yaml — managed by the service, safe to hand-edit
plates:
  M123456:
    owner: Anthony
    added: "2026-07-12"
  B98765:
    owner: Rita
    added: "2026-07-12"
```

### Adding/removing plates — three paths, easiest first

1. **Actionable notification (primary flow)**: unknown vehicle → HA push
   notification with snapshot and an **"Add as known"** action → the action
   publishes to `lumiolpr/plates/command` → service validates and persists to
   `plates.yaml`. Shipped as an HA blueprint.
2. **HA dashboard**: MQTT Discovery creates `text.lumiolpr_manage_plate` +
   add/remove buttons, and `sensor.lumiolpr_known_plates` whose attributes
   carry the full plate→owner list for display in a dashboard card.
3. **Hand-edit `plates.yaml`** — hot-reloaded on file change.

All paths funnel through the same validation: uppercase, strip
spaces/dashes, match against `plate_format`. The MQTT command topic accepts
JSON: `{"action": "add", "plate": "M123456", "owner": "Anthony"}` /
`{"action": "remove", "plate": "M123456"}`.

### Lebanon plate notes

Lebanese plates are dual-script (Arabic + Latin); recognition targets the
Latin region letter and Western digits. Normalization prefers digit
interpretation for the numeric part (O→0, I→1) and letter interpretation
for the leading region code.

Example gate automation (shipped as an HA blueprint in M4):

```yaml
trigger:
  - platform: state
    entity_id: event.lumiolpr_plate
condition:
  - "{{ trigger.to_state.attributes.known }}"
action:
  - service: cover.open_cover
    target: { entity_id: cover.driveway_gate }
```

**Security caveat**: a plate is not a credential — a printed plate defeats it.
Docs will recommend pairing gate automations with an additional condition
(time window, phone presence, etc.) rather than plate-alone.

## Repository layout

```
lumiolpr/
├── config.example.yaml      # camera URL, ROI polygon, known plates, MQTT, thresholds
├── src/lumiolpr/
│   ├── main.py              # pipeline orchestration
│   ├── stream.py            # RTSP ingest + auto-reconnect
│   ├── motion.py            # ROI motion gate
│   ├── recognizer.py        # fast-alpr wrapper (detect + OCR)
│   ├── consensus.py         # multi-frame voting, dedupe, known-plate fuzzy match
│   └── ha_mqtt.py           # discovery, entities, snapshots, availability
├── docker/                  # Dockerfile (arm64) + compose example with Mosquitto
├── docs/                    # this file, HA setup guide, camera placement guide
└── tests/                   # unit tests + sample-video regression test
```

## Milestones

1. **M1 — Skeleton**: config loading, RTSP ingest with auto-reconnect, motion
   gate with configurable ROI. Verifiable with any RTSP camera.
2. **M2 — Recognition**: fast-alpr integration; CLI mode to run against video
   files/images so detection/OCR can be tuned offline before pointing at the
   real driveway.
3. **M3 — HA integration**: consensus + known-plate logic, full MQTT Discovery
   entity set, snapshots.
4. **M4 — Packaging**: arm64 Dockerfile, docker-compose example, docs,
   gate-automation blueprint.
5. **M5 — Stretch**: recognition history web UI, Hailo-8L AI Kit acceleration
   (~10× detection speedup), multi-camera support, HA add-on packaging.

## Resolved decisions

1. **HA install type**: HA runs as a Docker container on the Pi — LumioLPR
   ships as a sibling compose service (M4 targets docker-compose, not an
   HA add-on).
2. **Plate region**: Lebanon — plate format validation and normalization
   defaults are set accordingly (see Configuration).
