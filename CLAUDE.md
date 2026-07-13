# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Lightweight license plate recognition service for a Raspberry Pi 5 (8GB) that
**shares the machine with Home Assistant** (both in Docker) — resource
frugality is a design requirement, not an optimization. Primary use case:
gate automation on known plates in **Lebanon** (plate format
`^[ABJMNSTZ]\d{1,7}$`, dual-script plates — recognition targets the Latin
letter + Western digits). Development plan and rationale: `docs/DESIGN.md`;
deployment runbook with report-back checkpoints: `docs/deploy-pi.md`.

## Commands

```bash
pip install -e '.[dev]'          # install (pulls fast-alpr[onnx] — the [onnx] extra is required)
pytest -q                        # unit tests (fast; no models, no broker needed)
pytest tests/test_plates.py -q   # single file
pytest tests/test_plates.py::TestConform -q            # single class/test

# End-to-end integration test (requires a broker; throwaway one:)
printf 'listener 18830 127.0.0.1\nallow_anonymous true\n' > /tmp/mosq.conf
mosquitto -c /tmp/mosq.conf -d
python scripts/simulate.py --port 18830

lumiolpr scan photo.jpg --plate-format '^[ABJMNSTZ]\d{1,7}$'   # offline recognition + ms/frame benchmark
lumiolpr run --config config.yaml                              # the actual service
```

CI (`.github/workflows/ci.yml`) runs `pytest` plus the full simulation on
every push — keep `scripts/simulate.py` passing.

## Architecture

One process, one pipeline (`src/lumiolpr/pipeline.py` orchestrates):

```
RTSPStream -> MotionGate -> Recognizer -> conform/normalize -> ConsensusTracker -> PlateStore.match -> HaMqtt
(stream.py)   (motion.py)   (recognizer.py)  (plates.py)        (consensus.py)      (plates.py)        (ha_mqtt.py)
```

Cross-file behaviors that matter when changing things:

- **The neural nets only run while MotionGate reports activity** (plus a
  `linger_seconds` tail). Idle CPU near zero is the core promise; don't add
  per-frame work outside the motion-gated path.
- **Recognition = fast-alpr** (pretrained ONNX plate detector + OCR, CPU).
  `fast_alpr` is imported lazily inside `Recognizer.__init__` so unit tests
  and config validation run without it; tests stub it via
  `sys.modules["fast_alpr"]` (see `tests/test_recognizer.py`,
  `scripts/simulate.py`).
- **Reads are filtered before consensus** (`pipeline._process_frame`): a read
  must fit `plate_format` after `conform()` (confusable-char swapping,
  letters-head/digits-tail) OR fuzzy-match a known plate — the latter keeps
  known foreign-format cars working.
- **ConsensusTracker**: emits once per plate after N agreeing reads, then a
  per-plate cooldown. `clear_window()` (called when motion ends) drops
  in-flight votes but cooldowns intentionally survive.
- **PlateStore owns plates.yaml**: atomic writes (tmp+rename), hand-edits
  hot-reloaded via mtime polling from the pipeline loop. Three edit paths
  (file, HA text+buttons, MQTT JSON on `<base>/plates/command`) all funnel
  through `PlateStore.add/remove`.
- **MQTT identity derives from `mqtt.base_topic`** (`HaMqtt._node`): client
  id, HA discovery node, unique_ids, device. This lets the simulator
  (base topic `lumiolpr-sim`) run against a production broker without
  kicking off or hijacking the live service. Don't hardcode `lumiolpr`
  anywhere in ha_mqtt.
- **Config split is deliberate**: `config.yaml` (static, `${ENV_VAR}`
  interpolation, validated in `config.py`) vs `plates.yaml` (living data).
  Unknown config keys are hard errors — update `config.py` dataclasses AND
  `config.example.yaml` together.

## Constraints & gotchas

- Pi 5 has **no H.264 hardware decode** — the service consumes the camera's
  ~720p substream; never point it at a 4K mainstream.
- Model downloads (first `Recognizer` init) come from GitHub releases; some
  sandboxes block this — unit tests and the simulator are designed to work
  without models.
- `RTSPStream` keeps only the latest frame (recognition must never lag
  behind reality) and reconnects with backoff; `read()` returns each frame
  at most once.
- HA-facing YAML in `blueprints/` uses HA-specific tags (`!input`) — plain
  `yaml.safe_load` fails on them by design; validate with a tolerant loader.
- A plate is not a credential (trivially spoofable); docs deliberately
  recommend pairing gate automations with extra conditions — keep that
  framing in any docs/blueprint changes.
