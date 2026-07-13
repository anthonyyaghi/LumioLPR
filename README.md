# LumioLPR

Lightweight license plate recognition for Raspberry Pi 5, built to sit
quietly next to Home Assistant on the same machine.

An RTSP camera watches your driveway; when a vehicle appears, LumioLPR reads
the plate and publishes to MQTT with Home Assistant Discovery — entities show
up in HA automatically, and opening the gate for a known plate is a
three-line automation (shipped as a blueprint).

```
RTSP substream ─► motion gate ─► plate detection ─► OCR ─► consensus ─► MQTT ─► HA
                  (idle 99% of    (YOLOv9-tiny,      (fast-  (multi-frame vote,
                   the time)       ONNX, CPU)         plate-  known-plate match,
                                                      ocr)    cooldown)
```

Detection and OCR come from [fast-alpr](https://github.com/ankandrew/fast-alpr)
(pretrained ONNX models, CPU-only, no training required). LumioLPR adds the
parts that make it a home service: motion gating so the Pi stays idle,
multi-frame consensus so one bad read never opens the gate, a hot-reloadable
known-plates list manageable from HA, and the MQTT/Discovery layer.

## Quick start (Docker)

```bash
git clone https://github.com/anthonyyaghi/LumioLPR.git && cd LumioLPR
mkdir -p deploy/lumiolpr
cp config.example.yaml deploy/lumiolpr/config.yaml
cp plates.example.yaml deploy/lumiolpr/plates.yaml
# edit deploy/lumiolpr/config.yaml: camera URL, motion ROI, MQTT credentials

cd docker
cp docker-compose.example.yaml docker-compose.yaml   # trim to just lumiolpr if HA/MQTT already run
CAM_USER=admin CAM_PASS=... MQTT_PASS=... docker compose up -d --build
```

First start downloads the ONNX models (~30 MB) into the config volume.

## Try it on files first

Tune recognition against photos/clips of your actual driveway before going
live — no camera or MQTT needed:

```bash
pip install .
lumiolpr scan driveway.jpg clip.mp4 --plate-format '^[ABJMNSTZ]\d{1,7}$'
```

## Simulate the whole flow (no camera needed)

`scripts/simulate.py` runs the real pipeline against a scripted driveway —
synthetic video, stubbed ALPR models with deliberate OCR noise — and checks
every MQTT message: discovery, events, cooldown, snapshots, plate management.

```bash
python scripts/simulate.py                      # against localhost broker
python scripts/simulate.py --host <broker-ip> \
    --username lumiolpr --password ...          # against your real broker
```

Pointing it at your **real** broker is the recommended pre-deploy step: the
LumioLPR device and a complete fake recognition sequence (known car →
unknown car → add-by-MQTT → known car) appear in Home Assistant, so you can
build dashboards and test blueprints before the camera is connected. It uses
base topic `lumiolpr-sim`, so it never collides with a live deployment.

## Home Assistant

Everything appears automatically under one **LumioLPR** device (MQTT
integration required): a `Plate` event entity for automations, last-plate
sensor, known-vehicle binary sensor, snapshot image, known-plates sensor,
and a text input + buttons for managing plates from a dashboard.

Import the blueprints from `blueprints/`:

- **Open gate for known plate** — trigger on the plate event, open a cover.
- **Unknown plate notification** — phone notification with the snapshot and
  an *Add as known* action button.

See [docs/ha-setup.md](docs/ha-setup.md) for a walkthrough,
[docs/deploy-pi.md](docs/deploy-pi.md) for the step-by-step Pi deployment
runbook, and [docs/DESIGN.md](docs/DESIGN.md) for the architecture.

## Managing known plates

Three ways, all equivalent:

1. Tap **Add as known** on an unknown-vehicle notification.
2. Dashboard: type `M123456:Anthony` into *Manage plate*, press *Add plate*.
3. Edit `plates.yaml` — picked up live, no restart.

## Security note

A plate is not a credential — a printed plate can defeat it. For gate
automations, pair the plate trigger with another condition (time window,
phone presence) via the blueprint's recommendation.

## Development

```bash
pip install -e '.[dev]'
pytest
```
