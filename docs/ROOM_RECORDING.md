# Private multi-take D455 recording

The recorder stores full RGB-D observations for later RTAB-Map and metric verification. The MP4 is a convenient visual review, not the reconstruction input. No model training, pose estimation, fusion, collision certification or cloud upload happens here.

## Requirements and camera

Run on the Jetson with ROS 2 Humble, rosbag2 SQLite, the existing aligned/synchronized D455 driver, Python NumPy, FFmpeg/FFprobe and FFplay. For the optional local buttons, install/use Python Tkinter on a machine with a display. Do not launch a second camera driver while one is active.

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=67 ROS_LOCALHOST_ONLY=1
cd ~/Jetson-RealSense-Perception/real-room-verification/tools
# Adjust the checkout path to this machine; the validation tools also live in
# /home/omega/room-recorder-tools on omega-orin.
take=$(python3 record_room.py start --export)
printf '%s\n' "$take"
# Move the camera slowly through overlapping views of a STATIC room.
python3 record_room.py stop "$take"
python3 record_room.py status "$take"
python3 record_room.py verify "$take"
python3 record_room.py replay "$take"
```

`start` returns a fresh UTC/UUID take path only after rosbag2 creates its SQLite file. `stop` sends SIGINT, waits for bag finalization, verifies it and, with `--export`, waits for MP4 completion. `record --seconds 15 --export` is the foreground timed equivalent; Ctrl-C requests the same clean stop. Do not use kill -9. Recording/export is serialized per root. Different takes are never overwritten. Files/directories created by the tool are private (umask 077; take directory 0700). Default root is `~/room-recordings`; `--root` selects another private local disk. No room imagery belongs in git.

Each take contains:

- `bag/`: uncompressed, finalized ROS 2 SQLite bag, unchanged source messages/timestamps.
- `take.json`, `recorder.log`, `supervisor.log` (daemon mode), `qos.yaml`.
- `verification.json`: topics, calibration/optical frame agreement, unique exact RGB/depth pairs, unmatched/duplicate headers and nominal-period gap estimates.
- `review/color.mp4`, `review/frames.json`, `review/ffmpeg.log` when exported.

Topics: color image, aligned-depth-to-color image, both corresponding camera-info streams, `/tf` and `/tf_static`. Sensor streams use best-effort/volatile QoS; `/tf_static` uses reliable/transient-local so existing static transforms are retained. Dynamic TF is captured if published; its absence is reported and is NOT replaced by invented poses.

The original ROS header and bag timestamps are preserved. Every recorded RGB frame is exported exactly once with video-frame index, video PTS, source header nanoseconds and recorded bag nanoseconds. Review video uses nominal constant FPS (default 30); gaps therefore shorten review playback relative to wall time. Use the manifest for time alignment, not MP4 frame number alone. `estimated_missing_intervals` estimates absent nominal sampling intervals, not an authoritative sensor/transport drop counter. Export checks encoded frame count with FFprobe and fully decodes the MP4 with FFmpeg. Existing `review/` is never overwritten. If export fails, the source bag stays intact and `review/failed.json` identifies the retained partial export; inspect rather than deleting/reusing it silently.

Without `--export`, a take ends as `saved`; run `python3 record_room.py export "$take"` once to create a review later. Failed takes are retained with their logs. Interrupted/unfinalized bags are not reported as ready. Do not manually edit process IDs/status to force recovery.

Replay RGB-D separately, isolated from live sensors:

```bash
ROS_DOMAIN_ID=168 ROS_LOCALHOST_ONLY=1 ros2 bag info "$take/bag"
ROS_DOMAIN_ID=168 ROS_LOCALHOST_ONLY=1 ros2 bag play "$take/bag"
```

## Recording button

After the CLI gate below, `record_room_ui.py` adds **Start new take**, **Stop and save**, and **Replay MP4** buttons and a take selector. It calls the same CLI, stays local, reconnects to an active take in its root and requires stopping/export completion before closing. Launch on the recording machine with its ROS environment sourced:

```bash
python3 record_room_ui.py --root "$HOME/room-recordings"
```

The button window passed Python compilation and a real Tk construction/shutdown smoke test on the workstation display (`DISPLAY=:1`, `--self-test`, exit 0). Interactive mouse-driven recording has not been validated in this session. CLI behavior and real-camera capture were validated independently. The UI starts no camera driver and exposes no HTTP service.

## Hardware evidence — 2026-11-26 Los Angeles

A D455 connected to the Jetson supplied 640×480 streams in domain 67. The recordings are private:

| Take | Bag duration | RGB / depth | Exact pairs | Unmatched RGB / depth | Nominal missing intervals RGB / depth |
| --- | --- | --- | --- | --- | --- |
| A | 15.156548351 s | 388 / 437 | 375 | 13 / 62 | 64 / 17 |
| B | 15.254342446 s | 392 / 442 | 385 | 7 / 57 | 65 / 15 |

Both used separate `start --export` and `stop` invocations; both rosbag2 exit codes were 0 and final status `ready`. Both bags passed SQLite integrity, opened with `ros2 bag info`, and replayed at 10× in domain 168 (exit 0). Each contains RGB, aligned depth, both camera infos, and one `/tf_static` message. No `/tf` publisher existed. Dimensions and optical frame agree; calibration sets match; all recorded depth frames have exact-stamp color calibration. There are no duplicate RGB/depth header stamps. Maximum header gap was approximately 133.49 ms. Frame losses/unmatched frames are real capture limitations, not hidden by export.

Both videos contain exactly their recorded RGB counts (388/392), have zero export omissions, passed full FFmpeg decode and FFprobe count, and played to completion with FFplay under SDL dummy video/audio drivers (both exit 0). This proves software replay, not a human visual inspection. Playback logs are private alongside each take. The original recordings remain on the Jetson.

The first attempt failed: Humble rejected a newer `--topics` spelling. The recorder now uses positional topics and tests cover that compatibility. These are current-camera-position workflow takes; no operator-led full-room sweep or geometry evaluation was performed.

## Next capture/reconstruction gate

Record slow overlapping sweeps of the same static room, improving capture throughput before relying on long sequences. Keep one independent video/bag take and one confirmed tape-measured distance out of tuning. Estimate camera poses and metric geometry using the [offline RTAB-Map replay](RTABMAP_REPLAY.md), then evaluate added takes against held-out evidence. Gaussian splatting is a later appearance layer; keep measured Gazebo collision geometry separate. Static camera extrinsics are not a moving-camera trajectory, and missing depth does not establish free space.

## Automated validation

Run full repository discovery with `python3 -m unittest discover -s tests -v`. The dashboard tests use loopback HTTP. The recorder tests cover private unique takes, duplicate/unmatched pairing, nominal gap estimates, PID reuse rejection, Humble positional topics, export-before-ready lifecycle, missing-topic rejection and the topic contract.
