"""Run from a full clone with python -m unittest discover -s tests -v.

Use a temporary checkout of the frozen starter. No changes to the live bot,
benchmarks, or evidence directories are needed, even after Phase 1.
"""

import io
import json
import shutil
import subprocess
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import phase1_benchmark as phase1


ROOT = Path(__file__).resolve().parents[1]
BASELINE = json.loads((ROOT / "benchmarks/phase1-baseline.json").read_text(encoding="utf-8"))


class Phase1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.output = cls.root / "phase1-artifacts"

        # Use the original Git blob even when the current controller has changed.
        # The Phase 3 GitHub Actions workflow must fetch full history (fetch-depth: 0).
        blob = BASELINE["baseline_controller"]["git_blob_sha"]
        try:
            cls.starter = subprocess.check_output(
                ["git", "cat-file", "blob", blob], cwd=ROOT, stderr=subprocess.PIPE
            )
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(
                f"Starter {blob} is missing. Use a full clone (git fetch --unshallow)."
            ) from exc
        (cls.root / "bot.py").write_bytes(cls.starter)
        for args in (
            ["init", "-q"],
            ["-c", "core.autocrlf=false", "add", "bot.py"],
            ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "commit", "-q", "--no-gpg-sign", "-m", "Temporary starter snapshot"],
        ):
            subprocess.run(["git", *args], cwd=cls.root, check=True)
        shutil.copyfile(ROOT / "run.py", cls.root / "run.py")
        for directory in ("skyfleet", "scenarios"):
            shutil.copytree(ROOT / directory, cls.root / directory,
                            ignore=shutil.ignore_patterns("__pycache__"))

        # One real run exercises all four maps twice and exports Cold Chain.
        overrides = patch.multiple(phase1, ROOT=cls.root, OUTPUT_DIR=cls.output)
        overrides.start()
        cls.addClassCleanup(overrides.stop)
        with redirect_stdout(io.StringIO()) as log:
            if phase1.main() != 0:
                raise AssertionError(log.getvalue())
        cls.log = (cls.output / "phase1-preflight.log").read_text(encoding="utf-8")
        cls.report = json.loads((cls.output / "phase1-baseline.json").read_text(encoding="utf-8"))
        cls.replay = json.loads((cls.output / "cold-chain-surge-replay.json").read_text(encoding="utf-8"))

    def test_all_four_maps_match_frozen_results(self):
        expected = {row["scenario_id"]: row for row in BASELINE["scenario_results"]}
        actual = self.report["scenario_results"]
        self.assertEqual(len(actual), 4)
        self.assertCountEqual([r["scenario_id"] for r in actual], list(expected))
        for row in actual:
            with self.subTest(scenario=row["scenario_id"]):
                saved = expected[row["scenario_id"]]
                self.assertEqual(row["status"], "passed")
                self.assertEqual(row["failures"], [])
                self.assertEqual(row["fleet"], saved["fleet"])
                self.assertEqual(row["score"], dict(saved["components"], total=saved["score"]))
                ops = dict(saved["operations"])
                ops["crashes"] = ops.pop("crashed_drones")
                # On-time and late counts are only available in the replay.
                ops.pop("ontime_deliveries", None)
                ops.pop("late_deliveries", None)
                self.assertEqual(row["operations"], ops)

    def test_runtime_and_runner_checks(self):
        self.assertEqual(self.report["preflight_exit_code"], 0)
        for row in self.report["scenario_results"]:
            with self.subTest(scenario=row["scenario_id"]):
                for check in ("security", "sandbox_load", "timing", "determinism", "metrics"):
                    self.assertTrue(row["checks"][check])
                for key, limit in (("init_cpu", 5000), ("decide_cpu_total", 30000),
                                   ("max_tick_wall", 2000)):
                    self.assertTrue(0 <= row["runtime_ms"][key] <= limit, key)

    def test_public_aggregate(self):
        scores = [r["score"]["total"] for r in self.report["scenario_results"]]
        average = sum(scores) / len(scores)
        aggregate = self.report["public_aggregate"]
        self.assertTrue(aggregate["complete"])
        self.assertEqual(aggregate["average_score"], round(average, 4))
        self.assertEqual(aggregate["minimum_score"], min(scores))
        self.assertEqual(aggregate["final_score"], round(.7 * average + .3 * min(scores), 4))
        self.assertEqual(aggregate["final_score"], BASELINE["public_aggregate"]["final_score"])

    def test_runner_exit_code_cannot_be_ignored(self):
        rows, checks = phase1.parse_baseline(self.log)
        with tempfile.TemporaryDirectory() as temp, patch.object(phase1, "OUTPUT_DIR", Path(temp)):
            report = phase1.write_reports(rows, checks, 1, {"valid": True})
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["preflight_exit_code"], 1)

    def test_cold_chain_replay(self):
        expected = BASELINE["cold_chain_replay_inspection"]
        self.assertEqual(self.replay["scenario_id"], "pub_03_cold_chain_surge")
        self.assertEqual(self.replay["engine_version"], BASELINE["engine_version"])
        self.assertEqual(self.replay["final_score"]["total_score"], next(
            row["score"] for row in BASELINE["scenario_results"]
            if row["scenario_id"] == self.replay["scenario_id"]
        ))
        ticks = [f["tick"] for f in self.replay["frames"]]
        self.assertEqual(expected["frames"], 240)
        self.assertEqual(ticks, list(range(expected["frames"])))
        events = self.replay["events"]
        self.assertEqual(Counter(e["type"] for e in events), expected["events"])
        stats = self.replay["final_score"]["stats"]
        for key, value in expected["final_stats"].items():
            self.assertEqual(stats[key], value, key)

    def test_first_crash_diagnosis(self):
        expected = BASELINE["cold_chain_replay_inspection"]
        crashes = [e for e in self.replay["events"] if e["type"] == "CRASH"]
        window = expected["crash_window"]
        self.assertEqual(crashes[0]["tick"], window["first_tick"])
        self.assertEqual(crashes[-1]["tick"], window["last_tick"])
        self.assertEqual(crashes[0]["drone_id"], window["first_crash_drone"])
        trace = expected["first_crash_battery_trace"]
        drones = [next(d for d in f["drones"] if d["id"] == trace["drone_id"])
                  for f in self.replay["frames"][64:69]]
        self.assertEqual([d["battery"] for d in drones], trace["ticks_64_to_68_battery"])
        self.assertEqual(drones[0]["debug_label"], trace["action"])
        self.assertTrue(drones[-1]["crashed"])
        crash = drones[-1]
        for hub in self.replay["hubs"]:
            distance_squared = (crash["x"] - hub["x"]) ** 2 + (crash["y"] - hub["y"]) ** 2
            self.assertGreater(distance_squared, 25 ** 2)

    def test_missing_map_prevents_aggregate(self):
        partial = self.log.rsplit("Checking scenario:", 1)[0]
        rows, checks = phase1.parse_baseline(partial)
        with tempfile.TemporaryDirectory() as temp, patch.object(phase1, "OUTPUT_DIR", Path(temp)):
            report = phase1.write_reports(rows, checks, 0, {"valid": True})
        self.assertEqual(report["status"], "failed")
        self.assertIsNone(report["public_aggregate"]["final_score"])
        self.assertEqual(rows[-1]["status"], "failed")
        self.assertTrue(rows[-1]["failures"])

    def test_missing_pass_markers_fail(self):
        for marker in ("[PASS] AST", "[PASS] SkyFleetController", "[PASS] Timing OK",
                       "[PASS] 100% deterministic", "Score:", "Fleet:", "Ops:"):
            with self.subTest(marker=marker):
                rows, _ = phase1.parse_baseline(self.log.replace(marker, "MISSING", 1))
                self.assertEqual(rows[0]["status"], "failed")
                self.assertTrue(rows[0]["failures"])

    def test_explicit_failure_overrides_pass_markers(self):
        log = self.log.replace("Fleet:", "[FAIL] Invalid fleet\n       Fleet:", 1)
        rows, _ = phase1.parse_baseline(log)
        self.assertTrue(rows[0]["failures"])
        self.assertEqual(rows[0]["status"], "failed")

    def test_uncommitted_bot_change_is_rejected(self):
        bot = self.root / "bot.py"
        self.addCleanup(bot.write_bytes, self.starter)
        edited = self.starter.replace(b'drone["battery"] < 40.0', b'drone["battery"] < 55.0')
        self.assertNotEqual(edited, self.starter)
        bot.write_bytes(edited)
        with redirect_stdout(io.StringIO()):
            self.assertFalse(phase1.verify_original_starter())

    def check_bad_replay(self, data):
        # Isolate the evidence gate from the runner by simulating a successful
        # export that wrote damaged data. Keep the genuine preflight output.
        def run(command, log_path):
            if "--check" in command:
                return self.log, 0
            path = Path(command[command.index("--save-replay") + 1])
            path.write_text(data, encoding="utf-8")
            return "", 0

        with tempfile.TemporaryDirectory() as temp, patch.multiple(
            phase1, OUTPUT_DIR=Path(temp), run_command=run
        ), redirect_stdout(io.StringIO()):
            code = phase1.main()
            report = json.loads((Path(temp) / "phase1-baseline.json").read_text(encoding="utf-8"))
        self.assertNotEqual(code, 0)
        self.assertFalse(report["replay"]["valid"])
        self.assertEqual(report["status"], "failed")

    def test_malformed_replay_is_rejected(self):
        self.check_bad_replay("{")

    def test_wrong_scenario_is_rejected(self):
        self.check_bad_replay(json.dumps(dict(self.replay, scenario_id="pub_01_valley_ops")))

    def test_truncated_replay_is_rejected(self):
        self.check_bad_replay(json.dumps(dict(self.replay, frames=self.replay["frames"][:-1])))
