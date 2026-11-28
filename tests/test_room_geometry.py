import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "score_room_geometry.py"


class RoomGeometryTest(unittest.TestCase):
    def score(self, scans, markdown=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            references = root / "references.json"
            references.write_text(json.dumps({
                "measurements": [{
                    "name": "gap", "endpoints": ["wall", "box"],
                    "tape_m": [0.89, 0.91], "minimum_usable_m": 0.85,
                }],
            }))
            paths = []
            for index, scan in enumerate(scans):
                path = root / f"scan-{index}.json"
                path.write_text(json.dumps(scan))
                paths.append(path)
            command = [sys.executable, str(SCRIPT), str(references), *map(str, paths)]
            if markdown:
                protocol = root / "protocol.md"
                protocol.write_text("Synthetic opening with three independent fixture IDs.")
                draft = root / "report.md"
                command += ["--source", "synthetic", "--protocol", str(protocol),
                            "--markdown", str(draft)]
            result = subprocess.run(command, capture_output=True, text=True)
            if markdown:
                self.assertEqual(result.returncode, 0, result.stderr)
                return result, draft.read_text()
            return result, hashlib.sha256(references.read_bytes()).hexdigest()

    def test_three_sweep_report_requires_remeasurement_when_decisions_disagree(self):
        scans = [
            {"capture_id": f"sweep-{index}",
             "points_m": {"wall": [0, 0, 0], "box": [0, width, 0]}}
            for index, width in enumerate((0.89, 0.91, 0.84), start=1)
        ]
        result, draft = self.score(scans, markdown=True)
        report = json.loads(result.stdout)
        self.assertEqual(report["source"], "synthetic")
        self.assertEqual(report["measurements"][0]["clearance_verdict"], "remeasure")
        self.assertIn("Verdict: **remeasure**", draft)

    def test_reports_signed_errors_and_decision_change(self):
        result, digest = self.score([
            {"capture_id": "sweep-a", "points_m": {"wall": [10, 0, 0], "box": [10, 0.8, 0]}},
            {"capture_id": "sweep-b", "points_m": {"wall": [0, 4, 0], "box": [1, 4, 0]}},
        ])
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["references_sha256"], digest)
        gap = report["measurements"][0]
        self.assertAlmostEqual(gap["tape_reference_m"], 0.9)
        self.assertAlmostEqual(gap["scan_difference_m"], 0.2)
        self.assertAlmostEqual(gap["scans"][0]["signed_error_m"], -0.1)
        self.assertTrue(gap["scans"][0]["decision_disagrees"])
        self.assertFalse(gap["scans"][1]["decision_disagrees"])

    def test_rejects_reused_capture(self):
        scan = {"capture_id": "same", "points_m": {}}
        result, _ = self.score([scan, scan])
        self.assertEqual(result.returncode, 2)
        self.assertIn("distinct capture IDs", result.stderr)

    def test_missing_endpoint_is_explicit(self):
        result, _ = self.score([
            {"capture_id": "a", "points_m": {}},
            {"capture_id": "b", "points_m": {"wall": [0, 0, 0], "box": [0, 1, 0]}},
        ])
        self.assertEqual(result.returncode, 0, result.stderr)
        gap = json.loads(result.stdout)["measurements"][0]
        self.assertEqual(gap["scans"][0]["missing_endpoints"], ["wall", "box"])
        self.assertIsNone(gap["scan_difference_m"])

    def test_rejects_nonfinite_coordinate(self):
        result, _ = self.score([
            {"capture_id": "a", "points_m": {"wall": [float("nan"), 0, 0]}},
            {"capture_id": "b", "points_m": {}},
        ])
        self.assertEqual(result.returncode, 2)
        self.assertIn("finite", result.stderr)
