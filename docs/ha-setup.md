# Home Assistant setup

Prerequisites: HA and a Mosquitto broker reachable from LumioLPR (the
`docker/docker-compose.example.yaml` stack provides both), and HA's **MQTT
integration** connected to that broker.

## 1. Entities appear automatically

When LumioLPR connects, MQTT Discovery creates a **LumioLPR** device with:

| Entity | Use it for |
|---|---|
| `event.lumiolpr_plate` | Automation trigger. Attributes: `plate`, `confidence`, `known`, `owner`, `matched_plate`, `camera`, `timestamp` |
| `sensor.lumiolpr_last_plate` | Dashboards, history |
| `binary_sensor.lumiolpr_known_vehicle` | "Someone we know just arrived" (auto-off after 30s) |
| `image.lumiolpr_last_capture` | Snapshot for notifications/dashboards |
| `sensor.lumiolpr_known_plates` | Count; full plate→owner list in attributes |
| `text.lumiolpr_manage_plate` + add/remove buttons | Plate management from a dashboard |

If nothing appears, check the MQTT integration is connected to the same
broker and watch `homeassistant/...` and `lumiolpr/...` topics with
**MQTT → Listen to a topic**.

## 2. Import the blueprints

*Settings → Automations & scenes → Blueprints → Import blueprint*, then paste
the GitHub URL of each file in [`blueprints/`](../blueprints), or copy them
into `config/blueprints/automation/lumiolpr/`.

**Open gate for known plate** — pick the plate event entity and your gate
cover. Strongly consider adding a condition (time window, a family phone at
home) when you create the automation: a plate can be photographed and
printed, so treat it as convenience, not security.

**Unknown plate notification** — pick the plate event entity and your
companion-app notify service (e.g. `notify.mobile_app_pixel`). When an
unknown car shows up you get the snapshot and an **Add as known** button;
tapping it registers the plate immediately.

## 3. Dashboard card

```yaml
type: vertical-stack
cards:
  - type: picture-entity
    entity: image.lumiolpr_last_capture
    camera_view: auto
  - type: entities
    title: LumioLPR
    entities:
      - sensor.lumiolpr_last_plate
      - binary_sensor.lumiolpr_known_vehicle
      - sensor.lumiolpr_known_plates
      - text.lumiolpr_manage_plate
      - button.lumiolpr_add_plate
      - button.lumiolpr_remove_plate
```

## 4. Managing plates over MQTT (for your own automations)

Publish JSON to `lumiolpr/plates/command`:

```json
{"action": "add", "plate": "M123456", "owner": "Anthony"}
{"action": "remove", "plate": "M123456"}
```

Plates are validated (2–10 alphanumerics) and written to `plates.yaml`
atomically; the known-plates sensor updates immediately.

## Tuning tips

- **Motion ROI**: draw it around where plates actually appear. Grab a frame
  (`ffmpeg -rtsp_transport tcp -i "$RTSP_URL" -frames:v 1 frame.jpg`), then
  express polygon points as fractions of width/height.
- **Camera settings**: at night, plates need a fast shutter (1/500+) to
  avoid motion blur — most cameras have a "license plate" or shutter
  priority mode. Plates should be ≥ ~100 px wide in the substream.
- **`lumiolpr scan`**: test recognition on saved clips before going live.
- **Cooldown**: `recognition.cooldown_seconds` controls how soon the same
  plate can re-trigger (default 2 minutes).
