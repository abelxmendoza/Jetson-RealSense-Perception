# Reconstruct a recorded D455 take with RTAB-Map

Use ROS 2 Humble with `rtabmap_ros` and `rmw_cyclonedds_cpp` installed
on the workstation. Use one finished bag per run and a new private output
directory for each take. Confirm
the recorded color, aligned depth, color camera info, and static transforms
with `ros2 bag info`. The commands use the topic names from the
[room recorder](ROOM_RECORDING.md).

In the first terminal, start the mapper and copy the printed run directory
for use in the export step.

```bash
source /opt/ros/humble/setup.bash
unset CYCLONEDDS_URI
export ROS_DOMAIN_ID=173 ROS_LOCALHOST_ONLY=1
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
umask 077
run=$(mktemp -d)
printf '%s\n' "$run"
export ROS_LOG_DIR="$run/ros"
ros2 launch rtabmap_launch rtabmap.launch.py \
  database_path:="$run/map.db" frame_id:=camera_link \
  rgb_topic:=/camera/camera/color/image_raw \
  depth_topic:=/camera/camera/aligned_depth_to_color/image_raw \
  camera_info_topic:=/camera/camera/color/camera_info \
  approx_sync:=false qos:=1 use_sim_time:=true rtabmap_viz:=false rviz:=false
```

When the mapper reports its subscriptions, play the bag from a second terminal
at the repository root. The bag clock drives RTAB-Map and the QoS override
provides reliable image delivery and retains the static camera transforms.

```bash
source /opt/ros/humble/setup.bash
unset CYCLONEDDS_URI
export ROS_DOMAIN_ID=173 ROS_LOCALHOST_ONLY=1
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
ros2 bag play /path/to/take/bag --delay 3 --rate 1 --clock 100 \
  --qos-profile-overrides-path real-room-verification/config/rtabmap-replay-qos.yaml
```

Let the mapper finish processing, then stop the launch with Ctrl+C so RTAB-Map
saves the database. Export the estimated camera poses and metric color cloud.

```bash
source /opt/ros/humble/setup.bash
rtabmap-export --cloud --poses_camera --output_dir "$run" "$run/map.db"
```

Keep the bag, logs, database, pose files, and cloud private. Review overlap,
odometry losses, and recovery of the two limiting surfaces before selecting
landmarks. Use the [clearance protocol](ROOM_GEOMETRY.md#darkstar-pilot-experiment)
to score independent takes against sealed tape readings.

## Hardware smoke check

A 32-pair subset of one existing stationary D455 take replayed with the
configuration above. It produced 32 odometry callbacks and 12 mapping
updates with the default settings. RTAB-Map kept one keyframe and had no
graph links to export. A second run added
`args:='--RGBD/LinearUpdate 0 --RGBD/AngularUpdate 0'` to the launch command
to exercise export on the stationary bag. It produced 12 estimated camera
poses and a 33,259-point PLY. This confirms replay and export on the sample.
The moving-sweep trajectory, geometric accuracy, and route clearance
still require field measurements. Use the default keyframe settings for
the first moving sweep.
