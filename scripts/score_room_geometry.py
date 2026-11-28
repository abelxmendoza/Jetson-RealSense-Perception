#!/usr/bin/env python3
"""Score independent room sweeps against predeclared tape references."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median


def read_object(path):
    payload = path.read_bytes()
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data, hashlib.sha256(payload).hexdigest()


def label(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected a nonempty name")
    return value


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("expected a finite number")
    return value


def score(references_path, scan_paths):
    references, references_hash = read_object(references_path)
    if len(scan_paths) < 2:
        raise ValueError("expected at least two captures")
    scans = []
    for path in scan_paths:
        scan, digest = read_object(path)
        capture_id = label(scan["capture_id"])
        points = {}
        for name, xyz in scan["points_m"].items():
            if not isinstance(xyz, list) or len(xyz) != 3:
                raise ValueError(f"{capture_id}/{name}: expected three coordinates in metres")
            points[label(name)] = tuple(map(number, xyz))
        scans.append((capture_id, digest, points))
    if len({capture_id for capture_id, _, _ in scans}) != len(scans):
        raise ValueError("expected distinct capture IDs for all sweeps")

    measurements = references["measurements"]
    if not isinstance(measurements, list) or not measurements:
        raise ValueError("expected at least one reference measurement")
    results = []
    names = set()
    for measurement in measurements:
        name = label(measurement["name"])
        if name in names:
            raise ValueError(f"duplicate measurement: {name}")
        names.add(name)
        endpoints = measurement["endpoints"]
        if not isinstance(endpoints, list) or len(endpoints) != 2 or endpoints[0] == endpoints[1]:
            raise ValueError(f"{name}: expected two distinct endpoint names")
        first, second = map(label, endpoints)
        tape_readings = measurement["tape_m"]
        if not isinstance(tape_readings, list) or len(tape_readings) < 2:
            raise ValueError(f"{name}: expected at least two tape readings")
        tape = list(map(number, tape_readings))
        if any(value <= 0 for value in tape):
            raise ValueError(f"{name}: tape readings must be positive")
        reference = median(tape)
        threshold = measurement.get("minimum_usable_m")
        if threshold is not None and number(threshold) <= 0:
            raise ValueError(f"{name}: minimum usable distance must be positive")
        scan_results = []
        for capture_id, _, points in scans:
            missing = [endpoint for endpoint in endpoints if endpoint not in points]
            result = {"capture_id": capture_id}
            if missing:
                result["missing_endpoints"] = missing
            else:
                distance = number(math.dist(points[first], points[second]))
                error = distance - reference
                result.update(estimate_m=distance, signed_error_m=error, absolute_error_m=abs(error))
                if threshold is not None:
                    result["decision_disagrees"] = (distance >= threshold) != (reference >= threshold)
            scan_results.append(result)
        estimates = [item["estimate_m"] for item in scan_results if "estimate_m" in item]
        verdict = None
        if threshold is not None:
            verdict = "remeasure"
            if len(estimates) == len(scans):
                if min(estimates) >= threshold and min(tape) >= threshold:
                    verdict = "pass"
                elif max(estimates) < threshold and max(tape) < threshold:
                    verdict = "fail"
        results.append({
            "name": name,
            "endpoints": endpoints,
            "tape_m": tape,
            "tape_reference_m": reference,
            "tape_spread_m": max(tape) - min(tape),
            "minimum_usable_m": threshold,
            "tape_readings_straddle_threshold": (
                None if threshold is None else min(tape) < threshold <= max(tape)
            ),
            "scan_difference_m": max(estimates) - min(estimates) if len(estimates) >= 2 else None,
            "clearance_verdict": verdict,
            "scans": scan_results,
        })
    return {
        "schema_version": 1,
        "references_sha256": references_hash,
        "captures": [{"capture_id": capture_id, "landmarks_sha256": digest}
                     for capture_id, digest, _ in scans],
        "measurements": results,
    }


def render_markdown(report, source, protocol_sha256):
    lines = [
        "# Clearance verification — technical report draft",
        "",
        f"Evidence source: **{source}** (operator-declared).",
        "",
        "## Methods",
        "",
        "For each opening, the reference is the median of repeated tape readings. "
        "Each reconstruction estimates the distance between two named endpoints. "
        "A pass requires every tape reading and every complete scan to meet the threshold. "
        "A fail requires all readings and scans below it. Mixed or missing evidence requires remeasurement.",
        "",
        "## Results",
    ]
    for gap in report["measurements"]:
        name = json.dumps(gap["name"], ensure_ascii=False)
        threshold = gap["minimum_usable_m"]
        readings = ", ".join(map(str, gap["tape_m"]))
        lines.extend(["", f"### {name}", "",
                      f"Tape readings (m): {readings}.",
                      f"Tape median: {gap['tape_reference_m']:.6f} m."])
        if threshold is not None:
            lines.append(f"Required gap: {threshold:.6f} m. Verdict: **{gap['clearance_verdict']}**.")
        spread = gap["scan_difference_m"]
        if spread is not None:
            lines.append(f"Observed scan range: {spread * 1000:.1f} mm.")
        lines.extend(["", "| Capture | Estimated gap (m) | Signed error (mm) |",
                      "| --- | ---: | ---: |"])
        for scan in gap["scans"]:
            capture = json.dumps(scan["capture_id"], ensure_ascii=False).replace("|", r"\|")
            estimate = scan.get("estimate_m")
            if estimate is None:
                lines.append(f"| {capture} | missing endpoints | — |")
            else:
                lines.append(f"| {capture} | {estimate:.6f} | {scan['signed_error_m'] * 1000:+.1f} |")
    lines.extend(["", "## Reproducibility", "",
                  f"- Tape references SHA-256: `{report['references_sha256']}`.",
                  f"- Protocol SHA-256: `{protocol_sha256}`.",
                  f"- Scorer SHA-256: `{hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}`."])
    for capture in report["captures"]:
        lines.append(f"- {json.dumps(capture['capture_id'])} landmark input SHA-256: "
                     f"`{capture['landmarks_sha256']}`.")
    lines.extend(["", "## Limitations", "",
                  "This result covers the selected cross-section and observed repeats. "
                  "The tape range is not a calibrated uncertainty interval. "
                  "Gazebo execution and physical robot clearance require separate evidence.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("references", type=Path)
    parser.add_argument("scans", type=Path, nargs="+")
    parser.add_argument("--markdown", type=Path, help="write a technical report draft")
    parser.add_argument("--source", choices=("synthetic", "hardware", "dataset"))
    parser.add_argument("--protocol", type=Path, help="operator methods and capture log")
    args = parser.parse_args()
    if args.markdown is not None and (args.source is None or args.protocol is None):
        parser.error("--markdown requires --source and --protocol")
    try:
        report = score(args.references, args.scans)
        if args.markdown is not None:
            protocol = args.protocol.read_bytes()
            if not protocol.strip():
                raise ValueError("protocol must describe the experiment")
            protocol_hash = hashlib.sha256(protocol).hexdigest()
            report["source"] = args.source
            report["protocol_sha256"] = protocol_hash
            with args.markdown.open("x", encoding="utf-8") as draft:
                draft.write(render_markdown(report, args.source, protocol_hash))
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
