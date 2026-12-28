"""Check the Phase 3 acceptance criteria without invoking run.py.

The runner log and replay fixtures are synthetic. The actual parser, comparison,
report writer and exit status all participate, with output confined to a tempdir.
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import phase3_benchmark as benchmark


SCORES = {
    "pub_01_valley_ops": 560.0,
    "pub_02_gale_corridor": 540.0,
    "pub_03_cold_chain_surge": 520.0,
    "pub_04_frontier_relay": 500.0,
}


def runner_log(scores):
    lines = [
        "[PASS] AST security & import check passed.",
        "[PASS] SkyFleetController loaded in sandbox successfully.",
    ]
    for name, score in scores.items():
        lines.extend([
            f"Checking scenario: {name}.json",
            "[PASS] Timing OK (init_cpu: 5.00 ms, total_cpu: 12000.00 ms, "
            "avg_wall: 50.000 ms, max_wall: 150.000 ms).",
            "[PASS] 100% deterministic across repeated runs.",
            "       Fleet: S:1 R:5 H:2 ($930/$1000, draft)",
            f"       Score: {score:.2f} (1000 base + early bonus) "
            f"(val={score - 325:.1f}, sla=100.0, eff=90.0, safe=125.0, early=+10.0)",
            "       Ops: deliv=80/145, recon=0/1, crashes=0, nfz=0, invalid=0",
        ])
    return "\n".join(lines + ["[RESULT] All pre-submission checks PASSED."])


def replay_for(scores):
    name = min(scores, key=scores.get)
    return {
        "scenario_id": name, "max_ticks": 240, "events": [],
        "frames": [dict(tick=i, drones=[], hubs=[], orders=[], storms=[]) for i in range(240)],
        "final_score": {"total_score": scores[name]},
    }


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.reference = {
            "scenario_results": [dict(scenario_id=k, score=v) for k, v in SCORES.items()],
            "phase1_comparison": {"phase2_aggregate": 521.0},
        }

    def check_report(self, *, passed=False, scores=None, log=None, replay=None,
                     runner_exit=0, export_exit=0, stale=False):
        if scores is None:
            scores = SCORES
        if replay is None:
            replay = replay_for(scores)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = root / "phase2.json"
            baseline.write_text(json.dumps(self.reference), encoding="utf-8")
            if stale:
                (root / "weakest-map-replay.json").write_text(json.dumps(replay), encoding="utf-8")

            def command(args, log_path):
                if "--check" in args:
                    self.assertIn("--all", args)
                    return (runner_log(scores) if log is None else log), runner_exit
                requested = args[args.index("--scenario") + 1]
                self.assertEqual(requested, min(scores, key=scores.get))
                path = Path(args[args.index("--save-replay") + 1])
                if not stale:
                    path.write_text(json.dumps(replay), encoding="utf-8")
                return "", export_exit

            with patch.multiple(benchmark, PHASE2_PATH=baseline, ARTIFACT_DIR=root,
                                run_command=command), redirect_stdout(io.StringIO()):
                result = benchmark.main()
            report = json.loads((root / "phase3-results.json").read_text(encoding="utf-8"))
        self.assertEqual(result == 0, passed, report["global_checks"])
        self.assertEqual(report["status"], "passed" if passed else "failed")
        return report

    def test_new_weakest_map_controls_export_and_aggregate(self):
        scores = dict(SCORES, pub_01_valley_ops=550, pub_02_gale_corridor=530,
                      pub_03_cold_chain_surge=510, pub_04_frontier_relay=560)
        report = self.check_report(passed=True, scores=scores)
        self.assertEqual(report["weakest_map_replay"]["scenario_id"], "pub_03_cold_chain_surge")
        aggregate = report["phase3_public_aggregate"]
        self.assertEqual(aggregate["final_score"], 529.25)
        self.assertEqual(aggregate["delta_vs_phase2"], 8.25)

    def test_aggregate_loss_limit_is_inclusive(self):
        for loss, allowed in ((10.00, True), (10.01, False)):
            with self.subTest(loss=loss):
                scores = {k: v - loss for k, v in SCORES.items()}
                report = self.check_report(scores=scores, passed=allowed)
                self.assertEqual(report["phase3_public_aggregate"]["score_guard"], allowed)

    def test_one_map_loss_limit_even_when_aggregate_improves(self):
        for loss, allowed in ((15.00, True), (15.01, False)):
            with self.subTest(loss=loss):
                scores = dict(SCORES, pub_01_valley_ops=560-loss, pub_04_frontier_relay=520)
                report = self.check_report(scores=scores, passed=allowed)
                self.assertGreater(report["phase3_public_aggregate"]["delta_vs_phase2"], 0)

    def test_missing_baseline_map_cannot_bypass_comparison(self):
        self.reference["scenario_results"].pop()
        self.check_report()

    def test_duplicate_baseline_row_is_not_unambiguous_evidence(self):
        self.reference["scenario_results"].append(dict(scenario_id="pub_01_valley_ops", score=555))
        self.check_report()

    def test_missing_preflight_map_blocks_aggregate(self):
        scores = dict(SCORES)
        del scores["pub_01_valley_ops"]
        report = self.check_report(scores=scores)
        self.assertIsNone(report["phase3_public_aggregate"]["final_score"])

    def test_explicit_failure_overrides_positive_markers(self):
        log = runner_log(SCORES).replace("Fleet:", "[FAIL] Invalid fleet\n       Fleet:", 1)
        report = self.check_report(log=log)
        self.assertEqual(report["scenario_results"][0]["status"], "failed")

    def test_safety_counters_independently_block_pass(self):
        for counter in ("crashes", "nfz", "invalid"):
            with self.subTest(counter=counter):
                log = runner_log(SCORES).replace(counter + "=0", counter + "=1", 1)
                self.check_report(log=log)

    def test_incomplete_runner_checks_cannot_pass(self):
        for marker in ("[PASS] AST", "[PASS] SkyFleetController", "[PASS] Timing OK",
                       "[PASS] 100% deterministic", "Ops:", "Fleet:"):
            with self.subTest(marker=marker):
                self.check_report(log=runner_log(SCORES).replace(marker, "MISSING", 1))

    def test_nonzero_runner_or_export_status_fails(self):
        for runner, export in ((1, 0), (0, 1)):
            with self.subTest(runner=runner, export=export):
                self.check_report(runner_exit=runner, export_exit=export)

    def test_wrong_replay_map(self):
        self.check_report(replay=dict(replay_for(SCORES), scenario_id="pub_01_valley_ops"))

    def test_wrong_replay_score(self):
        self.check_report(replay=dict(replay_for(SCORES), final_score={"total_score": 499.99}))

    def test_truncated_replay_even_if_declared_length_was_changed(self):
        for declared in (240, 239, 0):
            with self.subTest(declared=declared):
                replay = replay_for(SCORES)
                replay["max_ticks"] = declared
                replay["frames"] = replay["frames"][:min(declared, 239)]
                self.check_report(replay=replay)

    def test_duplicate_tick_or_malformed_frame(self):
        for key, value in (("tick", 39), ("orders", None), ("drones", {})):
            with self.subTest(field=key):
                replay = replay_for(SCORES)
                replay["frames"][40][key] = value
                self.check_report(replay=replay)

    def test_previous_replay_cannot_replace_missing_export(self):
        self.check_report(stale=True)

    def test_ambiguous_preflight_blocks_fail(self):
        self.check_report(log=runner_log(SCORES) + "\n" + runner_log(SCORES))

    def test_invalid_reference_scores_and_aggregate_fail_closed(self):
        for value in (None, False, float("nan"), float("inf")):
            with self.subTest(value=value):
                self.reference["scenario_results"][0]["score"] = value
                self.check_report()
        self.reference["scenario_results"][0]["score"] = 560
        self.reference["phase1_comparison"] = None
        self.check_report()
