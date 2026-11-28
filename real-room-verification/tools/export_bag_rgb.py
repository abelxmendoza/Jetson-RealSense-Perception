#!/usr/bin/env python3
"""Export ordered RGB frames from a finished Humble SQLite rosbag2 capture."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory


def source_images(bag, topic):
    for db in sorted(bag.glob("*.db3"), key=lambda p: int(p.stem.rsplit("_", 1)[-1])):
        uri = db.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True) as connection:
            if connection.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise ValueError(f"SQLite integrity check failed for {db.name}.")
            yield from connection.execute(
                """
                SELECT messages.timestamp, messages.data
                FROM messages JOIN topics ON messages.topic_id = topics.id
                WHERE topics.name = ? AND topics.type = 'sensor_msgs/msg/Image'
                  AND topics.serialization_format = 'cdr'
                ORDER BY messages.timestamp, messages.id
                """, (topic,),
            )


def capture_frames(bag, output, topic, fps, limit):
    import cv2
    import numpy as np
    from rclpy.serialization import deserialize_message
    from sensor_msgs.msg import Image

    frames = []
    period_ns = round(1e9 / fps)
    last_stamp = None
    due = 0
    rgb = output / "frames"
    rgb.mkdir()
    for bag_stamp, payload in source_images(bag, topic):
        if bag_stamp < due:
            continue
        image = deserialize_message(payload, Image)
        if image.encoding not in {"rgb8", "bgr8"}:
            raise ValueError(f"Unsupported color encoding: {image.encoding}")
        if image.step < image.width * 3 or len(image.data) < image.step * image.height:
            raise ValueError("Truncated RGB image.")
        h = image.header.stamp
        stamp = h.sec * 1_000_000_000 + h.nanosec
        if last_stamp is not None and stamp <= last_stamp:
            continue
        pixels = np.ndarray((image.height, image.width, 3), dtype=np.uint8,
                            buffer=bytes(image.data), strides=(image.step, 3, 1))
        if image.encoding == "rgb8":
            pixels = cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)
        ok, jpeg = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 93])
        if not ok:
            raise ValueError("OpenCV could not encode an RGB frame.")
        name = f"{len(frames):06d}.jpg"
        jpeg = jpeg.tobytes()
        (rgb / name).write_bytes(jpeg)
        frames.append({"file": f"frames/{name}", "source_stamp_ns": stamp,
                       "recorded_stamp_ns": bag_stamp, "sha256": hashlib.sha256(jpeg).hexdigest()})
        last_stamp = stamp
        due = bag_stamp + period_ns
        if len(frames) == limit:
            break
    if not frames:
        raise ValueError(f"No color images found on {topic}.")
    report = {"schema_version": 1, "input": "rosbag2_sqlite", "bag_name": bag.name,
              "topic": topic, "fps_cap": fps, "frame_count": len(frames),
              "encoding": "JPEG", "frames": frames}
    (output / "frames.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bag", type=Path, help="finished, uncompressed SQLite rosbag2 directory")
    parser.add_argument("output", type=Path, help="new output directory")
    parser.add_argument("--topic", default="/camera/camera/color/image_raw")
    parser.add_argument("--fps", type=float, default=4)
    parser.add_argument("--max-frames", type=int, default=120)
    args = parser.parse_args()
    if not math.isfinite(args.fps) or not 0 < args.fps <= 60 or args.max_frames < 1:
        parser.error("use a frame rate in (0, 60] and a positive frame limit")
    if not args.bag.is_dir() or not list(args.bag.glob("*.db3")):
        parser.error("expected a bag directory containing uncompressed .db3 files")
    if args.output.exists():
        parser.error("output directory already exists")
    try:
        with TemporaryDirectory(prefix=".rgb-export-", dir=args.output.parent) as temp:
            staged = Path(temp) / "export"
            staged.mkdir()
            capture_frames(args.bag, staged, args.topic, args.fps, args.max_frames)
            staged.rename(args.output)
    except (OSError, ValueError, sqlite3.Error, ImportError) as exc:
        parser.error(str(exc))
    print(args.output / "frames.json")


if __name__ == "__main__":
    main()
