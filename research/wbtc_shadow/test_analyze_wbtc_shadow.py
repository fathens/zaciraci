import copy
from decimal import Decimal
import json
import math
import unittest
from pathlib import Path

from analyze_wbtc_shadow import (
    RECEIPT_MARGIN_MS,
    WBTC,
    analyze,
    compare,
    censoring_breakdown,
    collection_timeline,
    decode,
    evidence_time,
    normalize,
    own_trade_index,
    prepare,
    quote,
    schedule_time,
    summarize,
)


def event(timestamp):
    now = timestamp * 1000

    def book(symbol):
        return dict(
            book=dict(symbol=symbol, bidPrice="1", askPrice="1"),
            requested_at_ms=now - 100,
            received_at_ms=now,
        )

    return dict(
        schema_version=2,
        event="market",
        details=dict(
            session_id="one",
            observation=dict(
                pool_id=974,
                observed_at_ms=now,
                pool_timestamp_ms=now - 1000,
                near_index=1,
                block_hash="block",
                pool=dict(
                    pool_kind="SIMPLE_POOL",
                    token_account_ids=[WBTC, "wrap.near"],
                    amounts=[str(10**8), str(1000 * 10**24)],
                    total_fee=30,
                ),
                btc=book("BTCUSDT"),
                near=book("NEARUSDT"),
            ),
        ),
    )


def guarded(document):
    """Add the receipt guard that the export writes, for the document's start."""
    start = document.get("requested_from_ms", document["covered_from_ms"])
    return dict(
        document,
        completeness_from_ms=start - RECEIPT_MARGIN_MS,
        receipt_margin_ms=RECEIPT_MARGIN_MS,
    )


class AnalysisTests(unittest.TestCase):
    def test_censoring_breakdown_preserves_sign_source_and_status(self):
        rows = [
            dict(
                relative_sign=sign,
                relative_bin="10-30",
                relative_source=source,
                status=status,
            )
            for sign, source, status in (
                ("positive", "initial_observation", "complete"),
                ("positive", "initial_observation", "market_gap"),
                ("negative", "initial_observation", "incomplete_window"),
                ("positive", "prior_observation_proxy", "missing_scheduled_start"),
                ("unknown", "unknown", "baseline_warmup"),
                ("zero", "initial_observation", "complete"),
            )
        ]
        breakdown = censoring_breakdown(rows)
        self.assertEqual(sum(item["total"] for item in breakdown), 6)
        self.assertEqual(sum(item["excluded"] for item in breakdown), 4)
        selected = next(
            item for item in breakdown
            if item["relative_sign"] == "positive"
            and item["relative_source"] == "initial_observation"
        )
        self.assertEqual(selected["rate"], 0.5)
        self.assertEqual(selected["status_counts"], {"complete": 1, "market_gap": 1})
        self.assertEqual(censoring_breakdown([]), [])

    def test_open_disabled_interval_is_json_serializable(self):
        result = analyze([
            dict(
                event="collection_disabled",
                details=dict(session_id="one", effective_at_ms=1000),
            )
        ])
        self.assertEqual(
            result["disabled_intervals"],
            [dict(start_epoch_seconds=1, end_epoch_seconds=None, open_ended=True)],
        )
        json.dumps(result, allow_nan=False)

    def test_decoder_is_defensive(self):
        for value in (
            [],
            None,
            42,
            "text",
            {"message": "plain log"},
            {"message": "[]"},
            {"shadow_market_event": "[]"},
        ):
            self.assertIsNone(decode(json.dumps(value)))
        raw = event(0)
        self.assertEqual(
            decode(
                json.dumps(
                    {"message": json.dumps({"shadow_market_event": json.dumps(raw)})}
                )
            ),
            raw,
        )

    def test_raw_validation_and_orientation(self):
        raw = event(10)["details"]["observation"]
        original = normalize(raw)
        raw["pool"]["token_account_ids"].reverse()
        raw["pool"]["amounts"].reverse()
        self.assertEqual(normalize(raw), original)
        for bad in ("NaN", "-1", "Infinity"):
            changed = copy.deepcopy(raw)
            changed["btc"]["book"]["bidPrice"] = bad
            with self.assertRaises(ValueError):
                normalize(changed)
        raw["pool_timestamp_ms"] = -30000
        with self.assertRaises(ValueError):
            normalize(raw)

    def test_integer_quotes_include_fees_and_rounding(self):
        sample = dict(near=1000, token=1000, fee=0)
        rounded, fractional = quote(sample, 100, True)
        self.assertEqual(rounded, 90)
        self.assertGreater(fractional, rounded)
        sample["fee"] = 1000
        self.assertEqual(quote(sample, 100, False)[0], 82)

    def test_baseline_is_causal_and_counts_distinct_buckets(self):
        events = [event(minute * 60) for minute in range(24 * 60)]
        before, _ = prepare(events)
        self.assertIsNone(before[100]["relative"])
        self.assertIsNotNone(before[-1]["relative"])
        changed = event(24 * 3600)
        changed["details"]["observation"]["pool"]["amounts"][1] = str(9999 * 10**24)
        after, _ = prepare(events + [changed])
        self.assertEqual(before, after[:-1])

    def test_duplicates_conflicts_and_invalid_observations(self):
        first = event(60)
        different = copy.deepcopy(first)
        different["details"]["observation"]["pool"]["total_fee"] = 20
        samples, counts = prepare(
            [
                first,
                first,
                different,
                event(120),
                dict(schema_version=2, event="market", details={}),
            ]
        )
        self.assertEqual(len(samples), 1)
        self.assertEqual(counts["conflicting_timestamps"], 1)
        self.assertEqual(counts["duplicate_observation"], 1)
        self.assertEqual(counts["invalid_observation"], 1)

    def test_deadline_execution_has_full_latency_and_fixed_input(self):
        window = [
            dict(time=minute * 60, near=1000 * 10**24, token=10**8, fee=30, relative=20)
            for minute in range(151)
        ]
        immediate = compare(window, Decimal(1), True, 0)
        self.assertEqual(immediate["improvement_bps"], 0)
        window[135]["token"] *= 2
        delayed = compare(window, Decimal(1), True, 120)
        self.assertEqual(delayed["wait_minutes"], 120)
        self.assertEqual(delayed["input_raw"], immediate["input_raw"])
        self.assertGreater(delayed["improvement_bps"], 9000)
        self.assertEqual(
            compare(window[:135], Decimal(1), True, 120)["status"],
            "incomplete_execution",
        )

    def test_all_caps_share_eligibility_and_report_censoring(self):
        events = [event(minute * 60) for minute in range(1801)]
        result = analyze(events, sizes=(Decimal(1),))
        reports = [
            row
            for row in result["reports"]
            if row["subset"] == "all_hours" and row["cohort"] == "all"
        ]
        self.assertEqual(len(reports), 8)
        self.assertTrue(
            all(row["status_counts"] == reports[0]["status_counts"] for row in reports)
        )
        self.assertTrue(all(row["mean_bps"] == 0 for row in reports))
        self.assertTrue(all(row["block_bootstrap_se_bps"] is None for row in reports))
        self.assertIn("incomplete_window", reports[0]["status_counts"])
        for report, diagnostic in zip(result["reports"], result["censoring_diagnostics"]):
            bins = diagnostic["censoring_by_sign_source"]
            self.assertEqual(sum(item["total"] for item in bins),
                             sum(report["status_counts"].values()))
            self.assertEqual(diagnostic["status_counts"], report["status_counts"])
            self.assertEqual(set(diagnostic), {
                "size_near", "cap_minutes", "side", "subset", "cohort",
                "status_counts", "censoring_by_sign_source"})
        filtered = [
            item
            for item in events
            if not 25 * 3600
            <= item["details"]["observation"]["observed_at_ms"] / 1000
            < 25 * 3600 + 600
        ]
        self.assertTrue(
            any(
                "market_gap" in row["status_counts"]
                for row in analyze(filtered, sizes=(Decimal(1),))["reports"]
            )
        )

    def test_daily_bootstrap_constant_and_empty_results(self):
        rows = [
            dict(
                time=day * 86400,
                status="complete",
                improvement_bps=5,
                fractional_improvement_bps=5,
                output_unit_bps=1,
            )
            for day in range(15)
        ]
        result = summarize(rows)
        self.assertEqual(result["block_bootstrap_se_bps"], 0)
        self.assertEqual(result["block_bootstrap_ci95_bps"], [5, 5])
        self.assertIsNone(summarize([])["mean_bps"])
        self.assertEqual(analyze([])["reports"], [])
        with self.assertRaises(ValueError):
            analyze([], window_minutes=138)

    def test_shared_fixture_and_malformed_logs(self):
        fixture = json.loads(
            Path(__file__).with_name("observation_fixture.json").read_text()
        )
        self.assertEqual(normalize(fixture["details"]["observation"])["fair"], 1)
        rejected = json.loads(
            Path(__file__).with_name("rejected_fixture.json").read_text()
        )
        self.assertEqual(rejected["details"]["reason"], "pool_age")
        self.assertEqual(rejected["details"]["scheduled_at_ms"], 1000000)
        samples, counts = prepare([rejected], max_pool_age=122)
        self.assertEqual(len(samples), 1)
        self.assertEqual(counts["rejected:pool_age"], 1)
        for line in (
            "{",
            '{"shadow_market_event":"{"}',
            "[" * 2000,
            '{"event":[],"schema_version":2,"details":{}}',
        ):
            self.assertIsNone(decode(line))

    def test_readme_quality_projection_keys_exist(self):
        keys = (
            "collection_diagnostics",
            "observation_counts",
            "diagnostics",
            "own_trade_coverage",
            "valid_observations",
            "excluded_disabled_windows",
            "disabled_intervals",
            "censoring_diagnostics",
            "input_diagnostics",
            "enable_alignment",
        )
        projection = "jq '{" + ", ".join(keys) + "}'"
        self.assertIn(projection, Path(__file__).with_name("README.md").read_text())
        fixtures = [
            json.loads(Path(__file__).with_name(name + "_fixture.json").read_text())
            for name in (
                "observation",
                "rejected",
                "collection",
                "enabled",
                "unavailable",
            )
        ]
        for events in ([], fixtures):
            result = analyze(events)
            self.assertTrue(set(keys).issubset(result))
            self.assertTrue({"reports", "orders"}.isdisjoint(keys))
            self.assertEqual(
                set(result["diagnostics"]),
                {"pool_age_seconds", "btc_spread_bps", "near_spread_bps"},
            )
        self.assertEqual(result["observation_counts"]["rejected:pool_age"], 1)
        self.assertIsNotNone(result["diagnostics"]["pool_age_seconds"])

    def test_drift_diagnostic_has_correct_sign_for_both_sides(self):
        for buy in (True, False):
            for ratio in (0.99, 1.01):
                window = [
                    dict(
                        time=minute * 60,
                        near=10**35,
                        token=10**35,
                        fee=0,
                        relative=20 if buy else -20,
                        fair=1.0,
                    )
                    for minute in range(151)
                ]
                window[135]["fair"] = ratio
                window[135]["near"] = int(10**35 * ratio)
                result = compare(window, Decimal(1), buy, 120)
                self.assertAlmostEqual(result["drift_adjusted_bps"], 0, places=4)

    def test_rejected_data_can_be_reprocessed_and_missing_start_is_counted(self):
        rejected = event(0)
        rejected["event"] = "market_rejected"
        rejected["details"]["reason"] = "pool_age"
        rejected["details"]["observation"]["pool_timestamp_ms"] = -121000
        self.assertEqual(len(prepare([rejected], max_pool_age=122)[0]), 1)
        result = analyze([rejected, event(3600)], sizes=(Decimal(1),))
        self.assertEqual(result["orders"][0]["status"], "missing_scheduled_start")
        self.assertEqual(result["orders"][0]["relative_bin"], "unknown")

    def test_own_trade_unknown_coverage_and_exclusion(self):
        events = [event(minute * 60) for minute in range(1801)]
        unknown = analyze(events, sizes=(Decimal(1),))
        self.assertTrue(
            all(row["own_trade_status"] == "unknown" for row in unknown["orders"])
        )
        document = dict(
            sender="bot.near",
            pending_enrichment_count=0,
            uncertain_enrichment_count=0,
            isolated_count=0,
            covered_from_ms=0,
            covered_until_ms=1800 * 60000,
            trades=[dict(sender="bot.near", timestamp_ms=25 * 3600000, pools=[974])],
        )
        result = analyze(events, sizes=(Decimal(1),), own_trades=guarded(document))
        self.assertTrue(
            any(row["own_trade_status"] == "present" for row in result["orders"])
        )
        self.assertTrue(
            any(
                row["own_trade_status"] == "absent_in_covered_window"
                for row in result["orders"]
            )
        )
        for report in result["reports"]:
            if report["cohort"] == "no_observed_own_trade":
                self.assertNotIn("present", report["own_trade_counts"])
                self.assertNotIn("unknown", report["own_trade_counts"])

    def test_gap_threshold_is_explicit_and_shared(self):
        events = [event(minute * 60) for minute in range(1801) if minute != 1501]
        strict = analyze(events, sizes=(Decimal(1),), max_gap=60)
        relaxed = analyze(events, sizes=(Decimal(1),), max_gap=120)
        self.assertGreater(
            sum(row["status"] == "market_gap" for row in strict["orders"]),
            sum(row["status"] == "market_gap" for row in relaxed["orders"]),
        )
        with self.assertRaises(ValueError):
            analyze([], max_gap=0)

    def test_gap_boundary_is_observed_time_not_missing_tick_count(self):
        for omitted, expected in (
            ({1501, 1502}, "complete"),
            ({1501, 1502, 1503}, "market_gap"),
        ):
            events = [
                event(minute * 60)
                for minute in range(1801)
                if minute not in omitted
            ]
            legacy = analyze(events, sizes=(Decimal(1),))
            for item in events:
                item["details"]["scheduled_at_ms"] = item["details"]["observation"][
                    "observed_at_ms"
                ]
            scheduled = analyze(events, sizes=(Decimal(1),))
            self.assertEqual(legacy["orders"], scheduled["orders"])
            selected = [row for row in legacy["orders"] if row["time"] == 25 * 3600]
            self.assertEqual(len(selected), 8)
            self.assertEqual({row["status"] for row in selected}, {expected})
        events = [
            event(minute * 60 + (0.001 if minute == 1503 else 0))
            for minute in range(1801)
            if minute not in (1501, 1502)
        ]
        selected = [
            row for row in analyze(events, sizes=(Decimal(1),))["orders"]
            if row["time"] == 25 * 3600
        ]
        self.assertEqual({row["status"] for row in selected}, {"market_gap"})

    def test_lookback_changes_membership_not_order_outcomes(self):
        events = [event(minute * 60) for minute in range(1801)]
        document = dict(
            sender="bot.near",
            pending_enrichment_count=0,
            uncertain_enrichment_count=0,
            isolated_count=0,
            covered_from_ms=-1440 * 60000,
            covered_until_ms=2000 * 60000,
            trades=[dict(sender="bot.near", timestamp_ms=21 * 3600000, pools=[974])],
        )
        previous_cohort = None
        previous_outcomes = None
        for lookback in (120, 240, 480, 1440):
            result = analyze(
                events, sizes=(Decimal(1),), own_trades=guarded(document),
                own_lookback_minutes=lookback,
            )
            cohort = {
                (row["time"], row["side"], row["cap_minutes"])
                for row in result["orders"]
                if row["own_trade_status"] == "absent_in_covered_window"
                and row["status"] == "complete"
            }
            outcomes = [
                {key: value for key, value in row.items() if key != "own_trade_status"}
                for row in result["orders"]
            ]
            if previous_cohort is not None:
                self.assertTrue(cohort.issubset(previous_cohort))
                self.assertEqual(outcomes, previous_outcomes)
            previous_cohort, previous_outcomes = cohort, outcomes

    def test_capture_requires_wrapper_and_counts_oversized_events(self):
        raw = event(0)
        self.assertIsNone(decode(json.dumps(raw), strict=True, require_wrapper=True))
        self.assertEqual(
            decode(
                json.dumps({"shadow_market_event": raw}),
                strict=True,
                require_wrapper=True,
            ),
            raw,
        )
        for line in (
            "x" * 65537,
            json.dumps({"shadow_market_event": {**raw, "padding": "x" * 8192}}),
        ):
            with self.assertRaises(ValueError):
                decode(line, strict=True, require_wrapper=True)
            self.assertIsNone(decode(line))

    def test_own_lookback_excludes_prior_trade_and_requires_coverage(self):
        events = [event(minute * 60) for minute in range(1801)]
        document = dict(
            sender="bot.near",
            pending_enrichment_count=0,
            uncertain_enrichment_count=0,
            isolated_count=0,
            covered_from_ms=0,
            covered_until_ms=1800 * 60000,
            trades=[
                dict(sender="bot.near", timestamp_ms=24 * 3600000 + 300000, pools=[974])
            ],
        )
        result = analyze(events, sizes=(Decimal(1),), own_trades=guarded(document))
        rows = [row for row in result["orders"] if row["time"] == 25 * 3600]
        self.assertTrue(all(row["own_trade_status"] == "present" for row in rows))
        document["trades"] = []
        document["covered_from_ms"] = 24 * 3600000
        rows = analyze(events, sizes=(Decimal(1),), own_trades=guarded(document))["orders"]
        self.assertTrue(
            all(
                row["own_trade_status"] == "unknown"
                for row in rows
                if row["time"] == 25 * 3600
            )
        )
        document["trades"] = [dict(sender="bot.near", timestamp_ms=0, pools=[974])]
        with self.assertRaises(ValueError):
            analyze(events, own_trades=guarded(document))

    def test_export_without_receipt_guard_cannot_declare_absence(self):
        events = [event(minute * 60) for minute in range(1801)]
        document = dict(
            sender="bot.near",
            pending_enrichment_count=0,
            uncertain_enrichment_count=0,
            isolated_count=0,
            covered_from_ms=-1440 * 60000,
            covered_until_ms=2000 * 60000,
            trades=[dict(sender="bot.near", timestamp_ms=21 * 3600000, pools=[974])],
        )
        legacy = analyze(events, sizes=(Decimal(1),), own_trades=document)
        self.assertFalse(legacy["own_trade_coverage"]["absence_eligible"])
        self.assertFalse(legacy["own_trade_coverage"]["receipt_guard_present"])
        statuses = {row["own_trade_status"] for row in legacy["orders"]}
        self.assertEqual(statuses, {"present", "unknown"})
        current = analyze(events, sizes=(Decimal(1),), own_trades=guarded(document))
        self.assertTrue(current["own_trade_coverage"]["absence_eligible"])
        self.assertIn(
            "absent_in_covered_window",
            {row["own_trade_status"] for row in current["orders"]},
        )

    def test_boundary_population_does_not_depend_on_first_sample_time(self):
        end = 28 * 3600
        late = [event(minute * 60) for minute in range(1801) if minute != 25 * 60]
        for events in ([event(minute * 60) for minute in range(1801)], late):
            result = analyze(events, sizes=(Decimal(1),), experiment_start=25 * 3600,
                             experiment_end=end)
            self.assertEqual({row["time"] for row in result["orders"]}, {25 * 3600})
            self.assertEqual(result["excluded_boundary_windows"], 3)
        tight = analyze(late, sizes=(Decimal(1),), experiment_start=25 * 3600,
                        experiment_end=25 * 3600 + 9239)
        self.assertEqual(tight["orders"], [])
        self.assertEqual(tight["excluded_boundary_windows"], 3)
        exact = analyze(late, sizes=(Decimal(1),), experiment_start=25 * 3600,
                        experiment_end=25 * 3600 + 9240)
        self.assertEqual({row["time"] for row in exact["orders"]}, {25 * 3600})

    def test_missing_start_uses_only_recent_prior_relative(self):
        events = [
            event(minute * 60) for minute in range(1801) if not 1500 <= minute <= 1504
        ]
        rows = analyze(events, sizes=(Decimal(1),))["orders"]
        selected = [row for row in rows if row["time"] == 25 * 3600]
        self.assertTrue(
            all(row["status"] == "missing_scheduled_start" for row in selected)
        )
        self.assertTrue(
            all(
                row["relative_source"] == "prior_observation_proxy"
                and row["relative_proxy_age_seconds"] == 60
                for row in selected
            )
        )
        events = [
            item
            for item in events
            if item["details"]["observation"]["observed_at_ms"] < 1484 * 60000
            or item["details"]["observation"]["observed_at_ms"] > 1504 * 60000
        ]
        selected = [
            row
            for row in analyze(events, sizes=(Decimal(1),))["orders"]
            if row["time"] == 25 * 3600
        ]
        self.assertTrue(all(row["relative_bin"] == "unknown" for row in selected))

    def test_disabled_intervals_are_not_censored_or_bridged(self):
        events = [
            event(minute * 60) for minute in range(2101) if not 1500 <= minute < 1680
        ]
        for name, minute in (
            ("collection_disabled", 1500),
            ("collection_enabled", 1680),
        ):
            events.append(
                dict(
                    event=name,
                    details=dict(session_id="one", effective_at_ms=minute * 60000),
                )
            )
        result = analyze(events, sizes=(Decimal(1),))
        self.assertGreater(result["excluded_disabled_windows"], 0)
        self.assertEqual(result["disabled_intervals"], [dict(
            start_epoch_seconds=1500 * 60, end_epoch_seconds=1680 * 60,
            open_ended=False)])
        self.assertFalse(
            any(23 * 3600 <= row["time"] < 28 * 3600 for row in result["orders"])
        )
        self.assertTrue(any(row["time"] == 28 * 3600 for row in result["orders"]))

    def test_incomplete_enrichment_cannot_declare_absence(self):
        document = dict(
            sender="bot.near",
            requested_from_ms=0,
            requested_until_ms=100000,
            covered_from_ms=0,
            covered_until_ms=100000,
            trades=[dict(sender="bot.near", timestamp_ms=1000, pools=[974])],
        )
        for pending in (None, 1):
            document["pending_enrichment_count"] = pending
            self.assertEqual(own_trade_index(document), ([1], None, None))
        document["pending_enrichment_count"] = 0
        self.assertEqual(own_trade_index(document), ([1], None, None))
        document.update(uncertain_enrichment_count=0, isolated_count=0)
        self.assertEqual(own_trade_index(document), ([1], None, None))
        self.assertEqual(own_trade_index(guarded(document)), ([1], 0, 100))
        for field in ("uncertain_enrichment_count", "isolated_count"):
            for count in (None, 1):
                document[field] = count
                self.assertEqual(own_trade_index(document), ([1], None, None))
            document[field] = 0
        document["covered_until_ms"] = None
        self.assertEqual(own_trade_index(document), ([1], None, None))
        for pending in (-1, True, "0"):
            document["pending_enrichment_count"] = pending
            with self.assertRaises(ValueError):
                own_trade_index(document)

    def test_missing_collection_transitions_are_visible_and_recovered(self):
        fixture = json.loads(
            Path(__file__).with_name("collection_fixture.json").read_text()
        )
        self.assertEqual(collection_timeline([fixture])[0], [(1000, math.inf)])
        disabled = dict(
            event="collection_disabled",
            details=dict(session_id="one", effective_at_ms=0),
        )
        intervals, diagnostics = collection_timeline([disabled])
        self.assertEqual(intervals, [(0, math.inf)])
        self.assertEqual(diagnostics["unterminated_disabled_intervals"], 1)
        for name in ("market", "market_rejected", "market_unavailable"):
            observed = event(60)
            observed["event"] = name
            intervals, diagnostics = collection_timeline([observed, disabled, observed])
            self.assertEqual(intervals, [(0, 60)])
            self.assertEqual(diagnostics["disabled_conflicts"], 1)
        observed["details"]["session_id"] = "two"
        intervals, diagnostics = collection_timeline([disabled, observed])
        self.assertEqual(intervals, [(0, 60)])
        self.assertEqual(diagnostics["sessions_missing_initial_state"], 1)
        self.assertEqual(diagnostics["disabled_session_resets"], 1)

    def test_recovery_fixture_times_have_distinct_priorities(self):
        def fixture(name):
            return json.loads(
                Path(__file__).with_name(name + "_fixture.json").read_text()
            )

        disabled, enabled, unavailable = (
            fixture(name) for name in ("collection", "enabled", "unavailable")
        )
        self.assertEqual(enabled["event"], "collection_enabled")
        self.assertEqual(unavailable["event"], "market_unavailable")
        self.assertEqual(evidence_time(enabled), enabled["details"]["effective_at_ms"])
        self.assertEqual(
            evidence_time(unavailable), unavailable["details"]["requested_at_ms"]
        )
        self.assertEqual(
            schedule_time(unavailable), unavailable["details"]["scheduled_at_ms"]
        )
        self.assertLess(schedule_time(unavailable), evidence_time(enabled))
        intervals, diagnostics = collection_timeline([unavailable, enabled, disabled])
        self.assertEqual(diagnostics["events_without_session_id"], 0)
        self.assertEqual(intervals, [(1000, 1060.1)])
        self.assertEqual(diagnostics["disabled_conflicts"], 0)
        self.assertEqual(
            collection_timeline([disabled, unavailable])[1]["disabled_conflicts"], 1
        )
        for name in ("observation", "rejected"):
            observed = fixture(name)
            details = observed["details"]
            self.assertEqual(
                evidence_time(observed), details["observation"]["observed_at_ms"]
            )
            self.assertEqual(schedule_time(observed), details["scheduled_at_ms"])
            details["scheduled_at_ms"] -= 200
            details["requested_at_ms"] -= 100
            self.assertGreater(evidence_time(observed), schedule_time(observed))

    def test_default_gap_tolerates_one_missed_tick_with_latency_jitter(self):
        events = [event(minute * 60) for minute in range(1801) if minute != 1501]
        for item in events:
            raw = item["details"]["observation"]
            if raw["observed_at_ms"] == 1502 * 60000:
                raw["observed_at_ms"] += 3000
        strict = analyze(events, sizes=(Decimal(1),), max_gap=120)
        default = analyze(events, sizes=(Decimal(1),))
        self.assertGreater(
            sum(row["status"] == "market_gap" for row in strict["orders"]),
            sum(row["status"] == "market_gap" for row in default["orders"]),
        )

    def test_drift_summary_uses_same_bootstrap_and_fractional_output(self):
        rows = [
            dict(
                time=day * 86400,
                status="complete",
                improvement_bps=5,
                drift_adjusted_bps=2,
                fractional_improvement_bps=5,
                output_unit_bps=1,
            )
            for day in range(15)
        ]
        summary = summarize(rows, "drift_adjusted_bps")
        self.assertEqual(summary["median_bps"], 2)
        self.assertEqual(summary["block_bootstrap_ci95_bps"], [2, 2])
        window = [
            dict(
                time=minute * 60,
                near=1000 * 10**24,
                token=1000,
                fee=0,
                relative=20,
                fair=1,
            )
            for minute in range(151)
        ]
        window[135]["token"] = 1001
        result = compare(window, Decimal(10), True, 120)
        expected = math.log(1001 / 1000) * 10000
        self.assertAlmostEqual(result["drift_adjusted_bps"], expected)


if __name__ == "__main__":
    unittest.main()
