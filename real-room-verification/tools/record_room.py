#!/usr/bin/env python3
"""Private multi-take ROS 2 RGB-D recorder. Source ROS Humble before use."""
import argparse
import fcntl
from collections import Counter
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import uuid


def write_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2) + '\n')
    tmp.replace(path)


def new_take(root):
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    take = root / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ-') + uuid.uuid4().hex[:8])
    take.mkdir(mode=0o700)  # exclusive creation: never reuse or overwrite a take
    return take


def record_topics(namespace):
    ns = namespace.rstrip('/')
    return [ns + suffix for suffix in ['/color/image_raw', '/aligned_depth_to_color/image_raw',
            '/color/camera_info', '/aligned_depth_to_color/camera_info']] + ['/tf', '/tf_static']


def process_start(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def same_process(state):
    return bool(state.get('process_start')) and process_start(state['pid']) == state['process_start']


def pairing_report(rgb, depth):
    a, b = Counter(rgb), Counter(depth)
    # Duplicate headers are reported, never silently treated as independent synchronized frames.
    exact = sum(a[t] == b[t] == 1 for t in a.keys() & b.keys())
    return dict(exact_pairs=exact, unpaired_rgb=len(rgb)-exact, unpaired_depth=len(depth)-exact,
                duplicate_rgb_stamps=len(rgb)-len(a), duplicate_depth_stamps=len(depth)-len(b))


def timing_report(stamps, fps):
    diffs = [b-a for a, b in zip(stamps, stamps[1:])]
    return {'frame_count': len(stamps), 'non_increasing_stamps': sum(d <= 0 for d in diffs),
            'max_gap_ns': max(diffs, default=0),
            'estimated_missing_intervals': sum(max(0, round(d*fps/1e9)-1) for d in diffs if d > 0),
            'gap_basis': 'nominal frame period; not a measured camera/transport drop counter'}


def bag_messages(bag):
    from rclpy.serialization import deserialize_message
    from rosidl_runtime_py.utilities import get_message
    databases = sorted(bag.glob('*.db3'))
    if not (bag / 'metadata.yaml').is_file() or not databases:
        raise ValueError('Expected a finalized uncompressed SQLite ROS 2 bag.')
    types = {}
    for db in databases:
        with sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True) as conn:
            if conn.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise ValueError('Bag SQLite integrity check failed: ' + db.name)
            for name, kind, stamp, payload in conn.execute(
                    'SELECT t.name,t.type,m.timestamp,m.data FROM messages m JOIN topics t ON t.id=m.topic_id ORDER BY m.timestamp,m.id'):
                if kind not in types:
                    types[kind] = get_message(kind)
                yield name, stamp, deserialize_message(payload, types[kind])


def verify(take, namespace, fps):
    topics = record_topics(namespace)
    counts, stamps, geometry, calibrations = Counter(), {}, {}, {}
    errors = []
    for topic, recorded, message in bag_messages(take / 'bag'):
        counts[topic] += 1
        if hasattr(message, 'header'):
            stamp = message.header.stamp.sec*1_000_000_000 + message.header.stamp.nanosec
            stamps.setdefault(topic, []).append(stamp)
            if hasattr(message, 'width'):
                geometry.setdefault(topic, set()).add((message.width, message.height, message.header.frame_id))
            if topic in topics[2:4]:
                calibrations.setdefault(topic, set()).add((tuple(message.k), tuple(message.d), message.distortion_model))
        if topic == topics[0] and message.encoding not in ('rgb8', 'bgr8'):
            errors.append('Unexpected color encoding: ' + message.encoding)
        if topic == topics[1] and message.encoding != '16UC1':
            errors.append('Expected aligned depth 16UC1, got ' + message.encoding)
    required = topics[:4] + ['/tf_static']
    errors.extend('Missing recorded topic: ' + t for t in required if not counts[t])
    if len({tuple(sorted(geometry.get(t, set()))) for t in topics[:4]}) != 1:
        errors.append('RGB/depth/calibration dimensions or optical frame differ.')
    if calibrations.get(topics[2]) != calibrations.get(topics[3]):
        errors.append('Color and aligned-depth calibration differ.')
    pairs = pairing_report(stamps.get(topics[0], []), stamps.get(topics[1], []))
    if not pairs['exact_pairs']:
        errors.append('No unique exact-header RGB/depth pairs.')
    info = Counter(stamps.get(topics[2], []))
    depth = set(stamps.get(topics[1], []))
    pairs['depth_with_exact_color_calibration'] = sum(info[t] == 1 for t in depth)
    report = {'schema_version': 1, 'ok': not errors, 'topics': dict(counts), 'pairing': pairs,
              'rgb_timing': timing_report(stamps.get(topics[0], []), fps),
              'depth_timing': timing_report(stamps.get(topics[1], []), fps),
              'geometry': {t: sorted(v) for t, v in geometry.items()},
              'dynamic_tf': 'recorded' if counts['/tf'] else 'absent (fixed camera extrinsics only; no camera trajectory)',
              'errors': sorted(set(errors)), 'nominal_fps': fps}
    write_json(take / 'verification.json', report)
    return report


def export_video(take, topic, fps):
    import numpy as np
    from rclpy.serialization import deserialize_message
    from sensor_msgs.msg import Image
    from export_bag_rgb import source_images  # shared read-only SQLite RGB source
    output = take / 'review'
    output.mkdir(mode=0o700)  # reruns cannot overwrite an earlier export
    rows, encoder, size = [], None, None
    try:
        with (output / 'ffmpeg.log').open('wb') as log:
            for bag_stamp, payload in source_images(take / 'bag', topic):
                msg = deserialize_message(payload, Image)
                if msg.encoding not in ('rgb8', 'bgr8') or msg.step < msg.width*3 or len(msg.data) < msg.step*msg.height:
                    raise ValueError('Invalid RGB image encoding or storage.')
                current = (msg.width, msg.height)
                if size is None:
                    size = current
                    encoder = subprocess.Popen(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'warning', '-n',
                        '-f', 'rawvideo', '-pixel_format', msg.encoding.replace('8', '24'),
                        '-video_size', f'{size[0]}x{size[1]}', '-framerate', str(fps), '-i', '-',
                        '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p',
                        '-movflags', '+faststart', str(output / 'color.mp4')], stdin=subprocess.PIPE, stderr=log)
                    encoding = msg.encoding
                if current != size or msg.encoding != encoding:
                    raise ValueError('RGB geometry or encoding changed within take.')
                pixels = np.ndarray((msg.height, msg.width, 3), dtype=np.uint8, buffer=bytes(msg.data), strides=(msg.step, 3, 1))
                encoder.stdin.write(pixels.tobytes())
                stamp = msg.header.stamp.sec*1_000_000_000 + msg.header.stamp.nanosec
                rows.append({'video_frame': len(rows), 'video_pts_ns': round(len(rows)*1e9/fps),
                             'source_stamp_ns': stamp, 'recorded_stamp_ns': bag_stamp})
            if encoder is None:
                raise ValueError('No RGB frames recorded.')
            encoder.stdin.close()
            if encoder.wait(timeout=120):
                raise ValueError('MP4 encoding failed; inspect private review/ffmpeg.log.')
        probe = subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0',
            '-show_entries', 'stream=nb_read_frames,width,height', '-of', 'json', str(output / 'color.mp4')], text=True)
        stream = json.loads(probe)['streams'][0]
        if int(stream['nb_read_frames']) != len(rows):
            raise ValueError('Encoded MP4 frame count differs from source.')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(output/'color.mp4'), '-f', 'null', '-'], check=True)
        write_json(output / 'frames.json', {'schema_version': 1, 'source': '../bag', 'topic': topic,
            'timing': 'constant nominal FPS review; source header and bag timestamps retained per frame',
            'fps': fps, 'frame_count': len(rows), 'export_dropped_frames': 0, 'frames': rows})
    except BaseException:
        if encoder and encoder.poll() is None:
            encoder.kill()
            encoder.wait()
        write_json(output / 'failed.json', {'status': 'export_failed', 'source_bag_unchanged': True})
        raise
    return output / 'color.mp4'


def bag_command(take, qos, topics):
    return ['ros2', 'bag', 'record', '-s', 'sqlite3', '-o', str(take/'bag'),
            '--qos-profile-overrides-path', str(qos), *topics]


def record(take, args):
    os.umask(0o077)
    take = take.resolve()
    lock = (take.parent / '.recorder.lock').open('a')
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise ValueError('Another recorder/export is active in this recordings root.')
    statefile = take / 'take.json'
    if statefile.exists():
        raise ValueError('Take already started; refusing to overwrite.')
    topics = record_topics(args.namespace)
    available = subprocess.check_output(['ros2', 'topic', 'list', '--no-daemon'], text=True).splitlines()
    missing = set(topics[:4] + ['/tf_static']) - set(available)
    if missing:
        raise ValueError('Camera preflight missing topics: ' + ', '.join(sorted(missing)))
    qos = take / 'qos.yaml'
    qos.write_text(''.join(f'{t}:\n  reliability: best_effort\n  durability: volatile\n  history: keep_last\n  depth: 100\n' for t in topics[:4]) +
        '/tf_static:\n  reliability: reliable\n  durability: transient_local\n  history: keep_last\n  depth: 100\n')
    state = {'schema_version': 1, 'status': 'starting', 'pid': os.getpid(), 'process_start': process_start(os.getpid()),
             'namespace': args.namespace, 'nominal_fps': args.fps, 'source': 'hardware',
             'started_utc': datetime.now(timezone.utc).isoformat(), 'topics': topics,
             'ros_domain_id': os.getenv('ROS_DOMAIN_ID'), 'ros_localhost_only': os.getenv('ROS_LOCALHOST_ONLY')}
    stop = False
    def request_stop(signum, frame):
        nonlocal stop
        stop = True
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, request_stop)
    write_json(statefile, state)
    try:
        with (take / 'recorder.log').open('wb') as log:
            child = subprocess.Popen(bag_command(take, qos, topics), stdout=log, stderr=log, start_new_session=True)
            ready_deadline = time.monotonic() + 10
            while child.poll() is None and not list((take/'bag').glob('*.db3')) and time.monotonic() < ready_deadline:
                time.sleep(.1)
            if child.poll() is not None:
                raise RuntimeError('rosbag2 failed during startup; inspect recorder.log.')
            if not list((take/'bag').glob('*.db3')):
                os.killpg(child.pid, signal.SIGINT)
                child.wait(timeout=30)
                raise RuntimeError('No bag file created during startup.')
            state['status'] = 'recording'
            write_json(statefile, state)
            deadline = time.monotonic() + args.seconds if args.seconds else math.inf
            while not stop and time.monotonic() < deadline and child.poll() is None:
                time.sleep(0.1)
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGINT)
            try:
                code = child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGTERM)
                child.wait(timeout=10)
                raise RuntimeError('Recorder did not finalize after SIGINT; inspect this take before reuse.')
            state['recorder_exit_code'] = code
            if code not in (0, -signal.SIGINT):
                raise RuntimeError('rosbag2 exited unsuccessfully; inspect recorder.log.')
        state['status'] = 'verifying'
        write_json(statefile, state)
        result = verify(take, args.namespace, args.fps)
        if not result['ok']:
            raise RuntimeError('Recorded bag failed verification; see verification.json.')
        state['status'] = 'exporting' if args.export else 'saved'
        state['stopped_utc'] = datetime.now(timezone.utc).isoformat()
        write_json(statefile, state)
        if args.export:
            export_video(take, topics[0], args.fps)
            state['status'] = 'ready'
    except BaseException as exc:
        state['status'] = 'failed'
        state['error'] = str(exc)
        raise
    finally:
        write_json(statefile, state)
        lock.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    for command in ('record', 'start', '_run'):
        c = sub.add_parser(command)
        c.add_argument('--root', type=Path, default=Path.home()/'room-recordings')
        c.add_argument('--namespace', default='/camera/camera')
        c.add_argument('--fps', type=float, default=30)
        c.add_argument('--seconds', type=float, default=0, help='0 means until stop/Ctrl-C')
        c.add_argument('--export', action='store_true', help='encode MP4 after clean bag stop')
        if command == '_run': c.add_argument('take', type=Path)
    for command in ('stop', 'status', 'verify', 'export', 'replay'):
        c = sub.add_parser(command)
        c.add_argument('take', type=Path)
    args = p.parse_args()
    try:
        if args.command in ('record', 'start', '_run'):
            if not math.isfinite(args.fps) or not 0 < args.fps <= 60 or not math.isfinite(args.seconds) or args.seconds < 0:
                raise ValueError('Use finite FPS in (0,60] and nonnegative duration.')
            os.umask(0o077)
            take = args.take if args.command == '_run' else new_take(args.root)
            if args.command == 'start':
                flags = ['--namespace', args.namespace, '--fps', str(args.fps), '--seconds', str(args.seconds)]
                if args.export: flags += ['--export']
                with (take/'supervisor.log').open('wb') as log:
                    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '_run', str(take), *flags],
                        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    if (take/'take.json').exists():
                        state = json.loads((take/'take.json').read_text())
                        if state['status'] != 'starting': break
                    if child.poll() is not None: raise RuntimeError('Start failed; see ' + str(take/'supervisor.log'))
                    time.sleep(.1)
                else: raise RuntimeError('Start timed out; inspect ' + str(take))
                if state['status'] == 'failed': raise RuntimeError(state['error'])
            else:
                print(take, flush=True)
                record(take, args)
            if args.command == 'start': print(take)
        else:
            take = args.take.expanduser().resolve()
            state = json.loads((take/'take.json').read_text())
            if args.command == 'stop':
                if state['status'] not in ('starting', 'recording') or not same_process(state):
                    raise ValueError('Take is not actively recording under its original process.')
                os.kill(state['pid'], signal.SIGINT)
                deadline = time.monotonic()+180
                while time.monotonic() < deadline:
                    state = json.loads((take/'take.json').read_text())
                    if state['status'] in ('ready', 'saved', 'failed'): break
                    time.sleep(.2)
                else: raise RuntimeError('Stop timed out; inspect status before any recovery.')
                if state['status'] == 'failed': raise RuntimeError(state['error'])
                print(json.dumps(state, indent=2))
            elif args.command == 'status': print(json.dumps(state, indent=2))
            elif state['status'] not in ('saved', 'ready'):
                raise ValueError('Take must be cleanly stopped and saved first.')
            elif args.command == 'verify':
                result = verify(take, state['namespace'], state['nominal_fps'])
                print(json.dumps(result, indent=2))
                if not result['ok']: return 1
            elif args.command == 'export': print(export_video(take, record_topics(state['namespace'])[0], state['nominal_fps']))
            elif args.command == 'replay':
                subprocess.run(['ffplay', '-autoexit', str(take/'review/color.mp4')], check=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        p.exit(1, str(exc)+'\n')
    return 0

if __name__ == '__main__': sys.exit(main())
