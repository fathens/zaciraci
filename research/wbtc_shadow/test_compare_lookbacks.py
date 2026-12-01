import copy
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from analyze_wbtc_shadow import analyze
from compare_lookbacks import LOOKBACKS, compare_reports, joint_contrast
from test_analyze_wbtc_shadow import event


def order(day, hour=0, value=1):
    timestamp = day * 86400 + hour * 3600
    return dict(
        time=timestamp, size_near="1", side="buy", cap_minutes=30,
        window_start=timestamp, window_end=timestamp + 9120,
        longest_lookback_covered=True, own_trade_status="absent_in_covered_window",
        status="complete", improvement_bps=value,
    )


def reports_fixture():
    base = analyze([], experiment_start=0, experiment_end=16 * 86400)
    result = {}
    for lookback in LOOKBACKS:
        report = copy.deepcopy(base)
        report["own_lookback_minutes"] = lookback
        report["own_trade_coverage"]["absence_eligible"] = True
        report["own_trade_coverage"]["receipt_guard_present"] = True
        report["orders"] = []
        for day in range(14):
            report["orders"].append(order(day, value=day))
            extra = order(day, hour=1, value=day + 4)
            if lookback >= 480:
                extra["own_trade_status"] = "present"
            report["orders"].append(extra)
        result[lookback] = report
    return result


class ContrastTests(unittest.TestCase):
    def test_shared_draws_preserve_day_effects_and_are_deterministic(self):
        reference = [order(day, value=day * 100) for day in range(14)]
        short = reference + [order(day, hour=1, value=day * 100 + 4) for day in range(14)]
        result = joint_contrast(short, reference, 0, 18)
        self.assertEqual(result, joint_contrast(short, reference, 0, 18))
        self.assertEqual(result["difference_bps"], 2)
        self.assertEqual(result["ci95_bps"], [2, 2])
        self.assertEqual(result["calendar_days"], 19)
        self.assertEqual(result["valid_draws"], 2000)
        self.assertEqual(result["status"], "exploratory_sensitivity")

    def test_empty_sparse_and_structurally_equal_cohorts(self):
        reference = [order(0)]
        self.assertEqual(joint_contrast([], [], 0, 1)["reason"], "empty_reference")
        same = joint_contrast(reference, reference, 0, 1)
        self.assertEqual(same["status"], "structural_equality")
        self.assertIsNone(same["ci95_bps"])
        sparse = joint_contrast(reference + [order(1)], reference, 0, 1)
        self.assertEqual(sparse["reason"], "insufficient_observed_days")

    def test_zero_difference_is_not_equivalence(self):
        reference = [order(day) for day in range(14)]
        short = reference + [order(day, hour=1) for day in range(14)]
        self.assertEqual(joint_contrast(short, reference, 0, 13)["status"], "inconclusive")

    def test_insufficient_valid_draws_withhold_interval(self):
        reference = [order(day) for day in range(14)]
        short = reference + [order(day, hour=1) for day in range(14)]
        with patch("compare_lookbacks.random.Random") as generator:
            generator.return_value.randrange.return_value = 20
            result = joint_contrast(short, reference, 0, 29)
        self.assertEqual(result["reason"], "insufficient_valid_draws")
        self.assertEqual(result["valid_draws"], 0)
        self.assertIsNone(result["ci95_bps"])

    def test_contrast_rejects_duplicate_mismatch_and_non_nested_inputs(self):
        original = order(0)
        for short, reference in (
            ([original, original], [original]),
            ([original], [order(1)]),
            ([original], [order(0, value=2)]),
        ):
            with self.assertRaises(ValueError):
                joint_contrast(short, reference, 0, 1)

    def test_reports_match_by_identity_and_partition_differences(self):
        reports = reports_fixture()
        reports[240]["orders"].reverse()
        result = compare_reports(reports, True, True)
        self.assertEqual(result["withholding_reasons"], [])
        group = result["groups"][0]
        self.assertEqual(group["population"], 28)
        self.assertEqual(group["cohorts"]["1440"]["count"], 14)
        self.assertEqual(group["adjacent_differences"]["240_minus_480"]["count"], 14)
        self.assertEqual(group["adjacent_differences"]["120_minus_240"]["count"], 0)
        for endpoint in group["contrasts"]["120"]["ci95_bps"]:
            self.assertAlmostEqual(endpoint, 2)

    def test_common_coverage_excludes_short_only_coverage(self):
        reports = reports_fixture()
        for report in reports.values():
            report["orders"][0]["longest_lookback_covered"] = False
        result = compare_reports(reports, True, True)["groups"][0]
        self.assertEqual(result["excluded_common_coverage"], 1)
        self.assertEqual(result["cohorts"]["120"]["count"], 27)
        self.assertEqual(result["cohorts"]["1440"]["count"], 13)
        self.assertEqual(result["contrasts"]["120"]["reason"], "insufficient_observed_days")

    def test_unverified_coverage_and_collection_conflicts_withhold(self):
        reports = reports_fixture()
        result = compare_reports(reports)
        self.assertIn("archive_boundaries_unverified", result["withholding_reasons"])
        self.assertIn("upstream_own_trade_completeness_unverified", result["withholding_reasons"])
        self.assertIsNone(result["groups"][0]["contrasts"]["120"]["ci95_bps"])
        for report in reports.values():
            report["collection_diagnostics"]["disabled_conflicts"] = 1
            report["own_trade_coverage"]["absence_eligible"] = False
        result = compare_reports(reports, True, True)
        self.assertIn("own_trade_coverage_unknown", result["withholding_reasons"])
        self.assertIn("collection_diagnostics_require_review", result["withholding_reasons"])

    def test_every_prerequisite_withholds_each_contrast(self):
        clean = compare_reports(reports_fixture(), True, True)
        self.assertEqual(clean["withholding_reasons"], [])
        self.assertIsNotNone(clean["groups"][0]["contrasts"]["120"]["ci95_bps"])

        def missing_guard(report):
            report["own_trade_coverage"]["receipt_guard_present"] = False

        def legacy_guard(report):
            del report["own_trade_coverage"]["receipt_guard_present"]

        def unknown_coverage(report):
            report["own_trade_coverage"]["absence_eligible"] = False

        def dropped(report):
            report["input_diagnostics"] = [dict(source_index=0, counts=dict(dropped_records=1),
                                                dropped_ranges=[])]

        def diagnostics(report):
            report["collection_diagnostics"]["unterminated_disabled_intervals"] = 1

        cases = (
            (missing_guard, True, True, "receipt_completeness_guard_missing"),
            (legacy_guard, True, True, "receipt_completeness_guard_missing"),
            (unknown_coverage, True, True, "own_trade_coverage_unknown"),
            (dropped, True, True, "archive_records_dropped"),
            (diagnostics, True, True, "collection_diagnostics_require_review"),
            (None, False, True, "archive_boundaries_unverified"),
            (None, True, False, "upstream_own_trade_completeness_unverified"),
        )
        for change, archive, own, reason in cases:
            reports = reports_fixture()
            if change:
                for report in reports.values():
                    change(report)
            result = compare_reports(reports, archive, own)
            with self.subTest(reason=reason):
                self.assertEqual(result["withholding_reasons"], [reason])
                for group in result["groups"]:
                    for contrast in group["contrasts"].values():
                        self.assertEqual(contrast["status"], "withheld")
                        self.assertEqual(contrast["reason"], "prerequisites_unverified")
                        self.assertIsNone(contrast["ci95_bps"])
                    self.assertEqual(group["cohorts"], clean["groups"][0]["cohorts"])

    def test_empty_longest_lookback_cohort_is_not_replaced(self):
        reports = reports_fixture()
        for report in reports.values():
            if report["own_lookback_minutes"] == 1440:
                for row in report["orders"]:
                    row["own_trade_status"] = "present"
        group = compare_reports(reports, True, True)["groups"][0]
        self.assertEqual(group["cohorts"]["1440"]["count"], 0)
        self.assertIsNone(group["cohorts"]["1440"]["mean_bps"])
        for contrast in group["contrasts"].values():
            self.assertEqual(contrast["status"], "withheld")
            self.assertEqual(contrast["reason"], "empty_reference")
            self.assertIsNone(contrast["difference_bps"])
            self.assertIsNone(contrast["ci95_bps"])

    def test_unknown_coverage_rows_never_enter_a_cohort(self):
        reports = reports_fixture()
        for report in reports.values():
            report["orders"][0]["own_trade_status"] = "unknown"
            report["orders"][2]["status"] = "market_gap"
        group = compare_reports(reports, True, True)["groups"][0]
        self.assertEqual(group["cohorts"]["120"]["count"], 26)
        self.assertEqual(group["exclusions"]["120"]["own_trade_counts"]["unknown"], 1)
        self.assertEqual(group["exclusions"]["120"]["market_status_counts"]["market_gap"], 1)

    def test_report_mismatches_fail_closed(self):
        for change in ("duplicate", "outcome", "population", "settings", "nesting", "bounds"):
            reports = reports_fixture()
            target = reports[1440]
            if change == "duplicate":
                target["orders"].append(target["orders"][0])
            elif change == "outcome":
                target["orders"][0]["improvement_bps"] += 1
            elif change == "population":
                target["orders"].pop()
            elif change == "settings":
                target["max_gap_seconds"] = 181
            elif change == "nesting":
                reports[120]["orders"][0]["own_trade_status"] = "present"
            elif change == "bounds":
                target["orders"][0]["window_start"] = -1
            with self.subTest(change=change), self.assertRaises(ValueError):
                compare_reports(reports, True, True)

    def test_control_and_opposite_signs(self):
        reports = reports_fixture()
        for report in reports.values():
            for row in report["orders"]:
                row["improvement_bps"] = -1 if row["time"] % 86400 == 0 else 5
        group = compare_reports(reports, True, True)["groups"][0]
        self.assertTrue(group["opposite_mean_signs"])
        for report in reports.values():
            for row in report["orders"]:
                row["cap_minutes"] = 0
        group = compare_reports(reports, True, True)["groups"][0]
        self.assertEqual(group["contrasts"]["120"]["status"], "control")


class BoundaryTests(unittest.TestCase):
    def test_bounds_preserve_warmup_but_exclude_outside_targets(self):
        events = [event(minute * 60) for minute in range(1801)]
        result = analyze(events, sizes=(Decimal(1),), experiment_start=25 * 3600,
                         experiment_end=28 * 3600)
        self.assertEqual({row["time"] for row in result["orders"]}, {25 * 3600})
        self.assertEqual({row["status"] for row in result["orders"]}, {"complete"})
        self.assertEqual(result["excluded_boundary_windows"], 3)

    def test_missing_boundary_logs_are_not_silently_shortened(self):
        result = analyze([], sizes=(Decimal(1),), experiment_start=0, experiment_end=14400)
        self.assertEqual({row["time"] for row in result["orders"]}, {0, 3600})
        self.assertEqual({row["status"] for row in result["orders"]}, {"missing_scheduled_start"})
        for start, end in ((0, None), (None, 1), (1, 1), (True, 2), (0, float("inf"))):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                analyze([], experiment_start=start, experiment_end=end)

    def test_cli_records_hashes_and_refuses_unknown_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            logs = Path(directory) / "archive.jsonl"
            own = Path(directory) / "own.json"
            logs.write_text("")
            own.write_text(json.dumps(dict(
                sender="bot.near", pending_enrichment_count=0,
                uncertain_enrichment_count=0, isolated_count=0,
                covered_from_ms=-86400000, covered_until_ms=86400000, trades=[],
            )))
            command = [sys.executable, str(Path(__file__).with_name("compare_lookbacks.py")),
                       str(logs), "--own-trades", str(own),
                       "--experiment-start", "0", "--experiment-end", "14400"]
            process = subprocess.run(command, capture_output=True, text=True, check=True)
            result = json.loads(process.stdout)
            self.assertEqual(len(result["inputs"]["logs"][0]["sha256"]), 64)
            self.assertIn("ANALYSIS_PLAN.md", result["code_sha256"])
            self.assertTrue(result["withholding_reasons"])
            logs.write_text('{"schema_version":1,"event":"market","details":{}}\n')
            process = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(process.returncode, 0)
            self.assertEqual(process.stdout, "")


if __name__ == "__main__":
    unittest.main()
