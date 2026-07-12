"""CLI: `lumiolpr run` (service) and `lumiolpr scan` (offline testing)."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path

from . import __version__

log = logging.getLogger("lumiolpr")


def _cmd_run(args: argparse.Namespace) -> int:
    from .config import ConfigError, load_config
    from .pipeline import Pipeline

    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        log.error("config error: %s", e)
        return 2

    pipeline = Pipeline(cfg)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: pipeline.stop())
    pipeline.run()
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    """Run recognition over image/video files — for tuning before pointing
    at the real driveway. No MQTT involved."""
    import cv2

    from .plates import conform, normalize
    from .recognizer import Recognizer

    import time

    recognizer = Recognizer(args.detector_model, args.ocr_model)
    seen: dict[str, float] = {}
    n_frames = 0
    infer_seconds = 0.0
    for path in args.paths:
        p = Path(path)
        if not p.is_file():
            log.error("no such file: %s", p)
            return 2
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
            frames = [(0, cv2.imread(str(p)))]
        else:
            cap = cv2.VideoCapture(str(p))
            frames = _video_frames(cap, stride=args.stride)
        for idx, frame in frames:
            if frame is None:
                continue
            started = time.perf_counter()
            readings = recognizer.recognize(frame)
            infer_seconds += time.perf_counter() - started
            n_frames += 1
            for r in readings:
                plate = conform(normalize(r.text), args.plate_format)
                print(f"{p.name}[{idx}]  {r.text!r} -> {plate}  conf={r.confidence:.2f}")
                seen[plate] = max(seen.get(plate, 0.0), r.confidence)
    if seen:
        print("\nPlates seen (best confidence):")
        for plate, conf in sorted(seen.items(), key=lambda kv: -kv[1]):
            print(f"  {plate}  {conf:.2f}")
    else:
        print("No plates recognized.")
    if n_frames:
        print(f"\n{n_frames} frames processed, "
              f"avg {1000 * infer_seconds / n_frames:.0f} ms/frame (detect+OCR)")
    return 0


def _video_frames(cap, stride: int):
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if idx % stride == 0:
            yield idx, frame
        idx += 1
    cap.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lumiolpr",
                                     description="Lightweight LPR for Raspberry Pi + Home Assistant")
    parser.add_argument("--version", action="version", version=f"lumiolpr {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command")

    run_p = sub.add_parser("run", help="run the recognition service")
    run_p.add_argument("--config", default="config.yaml", help="path to config.yaml")

    scan_p = sub.add_parser("scan", help="recognize plates in image/video files")
    scan_p.add_argument("paths", nargs="+", help="image or video files")
    scan_p.add_argument("--stride", type=int, default=5,
                        help="process every Nth video frame (default 5)")
    scan_p.add_argument("--plate-format", default=None,
                        help="regex used to conform/normalize reads")
    scan_p.add_argument("--detector-model", default="yolo-v9-t-384-license-plate-end2end")
    scan_p.add_argument("--ocr-model", default="cct-xs-v2-global-model")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.command == "scan":
        return _cmd_scan(args)
    if args.command == "run":
        return _cmd_run(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
