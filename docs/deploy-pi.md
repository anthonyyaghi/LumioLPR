# Deploying on the Raspberry Pi 5 — step-by-step runbook

Work through the steps in order; each one proves something before the next
depends on it. Where it says **report**, that's the output worth sharing if
something looks off (or just to confirm all is well).

Assumptions: 64-bit Raspberry Pi OS (or similar), Home Assistant and
Mosquitto already running in Docker, RTSP camera on the LAN.

## 1. Sanity check the host

```bash
uname -m && python3 --version && free -h | head -2 && docker --version
```

Expect `aarch64`, Python ≥ 3.10, ~8 GB total memory. **Report** this once.

## 2. Clone and run the unit tests

```bash
git clone -b claude/license-plate-recognition-rpi-nq09zu \
    https://github.com/anthonyyaghi/LumioLPR.git
cd LumioLPR
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
pytest -q
```

Expect `32 passed`. This also proves onnxruntime/opencv wheels install on
the Pi. **Report** any install or test failure verbatim.

## 3. First real recognition + speed benchmark

Grab a snapshot from the camera (fill in credentials/path — the substream
URL you'll later put in config.yaml), then run recognition on it:

```bash
ffmpeg -rtsp_transport tcp -i "rtsp://USER:PASS@CAMERA_IP:554/SUBSTREAM_PATH" \
    -frames:v 1 -y gate.jpg
lumiolpr scan gate.jpg --plate-format '^[ABJMNSTZ]\d{1,7}$'
```

First run downloads the ONNX models (~30 MB). If a car with a visible plate
is in frame, you should see it read. The last line prints
`avg N ms/frame (detect+OCR)` — this is the number that decides our fps
budget. **Report** the recognized text (vs the real plate) and the ms/frame.

Ideally repeat with a few photos: day, night, car at the actual gate
position. If plates read wrong or not at all, save those images — we tune
before going live.

## 4. Simulate against the real broker (HA dry run)

```bash
python scripts/simulate.py --host MOSQUITTO_IP --username MQTT_USER --password MQTT_PASS
```

Expect `SIMULATION PASSED` and all checks `PASS`. Then open Home Assistant →
Settings → Devices & services → MQTT: a device **LumioLPR (lumiolpr-sim)**
appeared and just played a full recognition sequence. Poke around: last
plate sensor, snapshot image, add a plate from the text entity. This is the
moment to import the blueprints from `blueprints/` and wire a test
automation against the sim device. **Report** PASS/FAIL and whether the
device showed up in HA.

When done experimenting, remove the sim device:

```bash
python scripts/simulate.py --host MOSQUITTO_IP --username MQTT_USER \
    --password MQTT_PASS --cleanup
```

## 5. Configure and launch the real service

```bash
mkdir -p ~/lumiolpr-config
cp config.example.yaml ~/lumiolpr-config/config.yaml
cp plates.example.yaml ~/lumiolpr-config/plates.yaml
nano ~/lumiolpr-config/config.yaml   # camera URL, ROI, MQTT host/creds
```

For the motion ROI: look at `gate.jpg` from step 3 and pick polygon corners
as fractions of width/height covering where plates appear.

Then either add the `lumiolpr` service to your existing compose file (see
`docker/docker-compose.example.yaml` — note the `cpus: 2` / `mem_limit`
lines), or run it directly:

```bash
docker build -t lumiolpr -f docker/Dockerfile .
docker run -d --name lumiolpr --restart unless-stopped \
    -v ~/lumiolpr-config:/config \
    -e CAM_USER=... -e CAM_PASS=... -e MQTT_PASS=... \
    --cpus 2 --memory 1500m lumiolpr
docker logs -f lumiolpr
```

Healthy startup logs: models loaded → `RTSP stream connected` →
`MQTT connected` → `pipeline running`. **Report** the first ~20 log lines.

## 6. Live verification

- Walk or drive through the camera view: `binary_sensor`/event should fire
  within a couple of seconds; check the snapshot image entity.
- Watch CPU while idle vs during an event: `docker stats lumiolpr`
  (idle should be a few percent; events well under 2 cores). **Report**
  both numbers and the observed latency.
- Point the real gate blueprint at `event.lumiolpr_plate` once you're happy.

## Troubleshooting quick refs

- **No entities in HA**: is HA's MQTT integration on the same broker?
  Use MQTT → "Listen to a topic" on `lumiolpr/#` while the service runs.
- **Stream won't connect**: test the exact URL with
  `ffprobe -rtsp_transport tcp "rtsp://..."` from the Pi.
- **Plates misread**: collect a few `gate.jpg` samples and share them +
  `lumiolpr scan` output; thresholds/normalization are tunable in config.
- **High idle CPU**: the motion gate should keep idle low — check the ROI
  isn't catching a tree/flag moving in the wind (raise `min_area` or
  `delta_threshold`, or tighten the polygon).
