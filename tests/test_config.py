import pytest

from lumiolpr.config import ConfigError, load_config

MINIMAL = """
camera:
  rtsp_url: rtsp://cam/stream
"""


def write(tmp_path, text):
    p = tmp_path / "config.yaml"
    p.write_text(text)
    return p


def test_minimal_config_with_defaults(tmp_path):
    cfg = load_config(write(tmp_path, MINIMAL))
    assert cfg.camera.rtsp_url == "rtsp://cam/stream"
    assert cfg.camera.fps == 5.0
    assert cfg.recognition.consensus_frames == 3
    assert cfg.mqtt.base_topic == "lumiolpr"
    # relative plates_file resolves next to the config file
    assert cfg.plates_file == tmp_path / "plates.yaml"


def test_env_interpolation(tmp_path, monkeypatch):
    monkeypatch.setenv("CAM_PASS", "s3cret")
    cfg = load_config(write(tmp_path, """
camera:
  rtsp_url: rtsp://admin:${CAM_PASS}@cam/stream
"""))
    assert cfg.camera.rtsp_url == "rtsp://admin:s3cret@cam/stream"


def test_missing_env_var_is_an_error(tmp_path, monkeypatch):
    monkeypatch.delenv("NOPE", raising=False)
    with pytest.raises(ConfigError, match="NOPE"):
        load_config(write(tmp_path, "camera:\n  rtsp_url: rtsp://${NOPE}@cam/s\n"))


def test_missing_rtsp_url_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="rtsp_url"):
        load_config(write(tmp_path, "camera:\n  name: x\n"))


def test_unknown_option_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="typo_option"):
        load_config(write(tmp_path, MINIMAL + "motion:\n  typo_option: 1\n"))


def test_bad_roi_rejected(tmp_path):
    with pytest.raises(ConfigError, match="roi"):
        load_config(write(tmp_path, MINIMAL + "motion:\n  roi: [[0.1, 2.0], [0.2, 0.2], [0.3, 0.3]]\n"))


def test_bad_plate_format_rejected(tmp_path):
    with pytest.raises(ConfigError, match="plate_format"):
        load_config(write(tmp_path, MINIMAL + 'recognition:\n  plate_format: "["\n'))
