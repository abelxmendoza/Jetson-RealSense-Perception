# Held-out room geometry check

Use this check for one measured room corner and two independently recorded
sweeps. Before reconstructing either bag, choose identifiable endpoint pairs,
define how you will locate them in each cloud, and take at least two tape
readings per pair. For a straight-route clearance check, use opposing
points at the same height and longitudinal station on the limiting surfaces.
Record that station and how it was chosen. Derive the minimum usable gap from
the simulated footprint width and the clearance required on both sides.

Example reference file with illustrative numbers

```json
{
  "measurements": [
    {
      "name": "straight_route_gap",
      "endpoints": ["wall_mark", "box_edge"],
      "tape_m": [0.89, 0.91],
      "minimum_usable_m": 0.85
    }
  ]
}
```

Extract endpoints from each reconstruction independently, using the same
rule and metric coordinate units. Export named 3D coordinates to one JSON
file per sweep. The coordinates within each sweep must share a frame.
Frames may differ across sweeps because the scorer uses the distance between
points. Leave out an endpoint if its surface cannot be recovered reliably.

Example landmark file with illustrative coordinates

```json
{
  "capture_id": "sweep-a",
  "points_m": {
    "wall_mark": [0.0, 0.0, 0.25],
    "box_edge": [0.0, 0.8, 0.25]
  }
}
```

```bash
python3 scripts/score_room_geometry.py references.json sweep-a.json sweep-b.json > geometry-report.json
```

The report includes the tape median and range, each scan's signed and absolute
difference from the median, and the absolute difference between sweeps.
With a minimum gap supplied, the report flags decision disagreements and
whether the tape readings straddle the threshold. Treat a straddle as
inconclusive at the observed tape repeatability. A tape range is a record of
repeat readings, with systematic tape and endpoint uncertainty still present.

Keep the source cloud and bag identifiers, reconstruction configuration, and
endpoint extraction notes alongside the JSON inputs. The report hashes the
three JSON input files and uses operator-supplied capture IDs. Establish
capture independence from your recording log. The score applies to the
selected dimensions and stations. The Gazebo route still needs a separate
footprint and contact check.

## Darkstar pilot experiment

Set up one adjustable opening with two rigid matte obstacles. Mark the two
limiting faces at the same height and station. Lock the rover footprint,
per-side clearance, and width threshold before seeing scan results. Set the
threshold to footprint width plus twice the per-side requirement. Measure one
clearly passing opening and one near the threshold. At each setting, record
three independent takes and repeated tape readings. Leave the tape readings
out of reconstruction and endpoint picking. Use a fresh results directory for
each run.

Create a local methods log named `protocol.md` before recording. Record the
date, case ID, footprint, clearance requirement, endpoint selection rule, tape
resolution, and repeat count. After recording, add each bag identifier or hash,
camera calibration and settings, reconstruction version and options, extraction
notes, and any exclusions. Preserve original measurements and log any
protocol changes with dates. Record separate settings in separate runs if
their three sweeps were recorded separately.

```bash
python3 scripts/score_room_geometry.py "$run/references.json" \
  "$run/sweep-a.json" "$run/sweep-b.json" "$run/sweep-c.json" \
  --source hardware --protocol "$run/protocol.md" \
  --markdown "$run/report.md" > "$run/report.json"
```

Use `--source synthetic` for generated inputs. The scorer produces the
machine-readable result and a Markdown technical report draft in the same
invocation. The draft records tape readings, scan variation, per-capture
error, and hashes for the protocol, references, landmarks, and scorer.
Existing Markdown drafts are protected from overwrite. The verdict is
`pass` when all tape and scan estimates meet the threshold, `fail` when all
are below, and `remeasure` for mixed readings or missing endpoints. These
are observed geometric results for the selected station.

For the Gazebo stage, build separate primitive worlds from the tape reference
and scan estimates. Hold footprint, route, and clearance rule fixed. Record
the robot model version, world hashes, route and collision outcomes, and
minimum clearance. Add those results to the draft once they are measured.

For release, review the draft, add a study question, prior work, scope,
limitations and data availability, then verify the run on an exportable
fixture. Include the methods log, report JSON, allowed inputs, and scorer
revision in the release. Use a versioned repository release and optionally
archive the reviewed bundle for a DOI. Keep private room and customer data
local unless explicitly cleared for release.
