import copy
from decimal import Decimal
import json
import unittest

from analyze_wbtc_shadow import (
    WBTC,
    analyze,
    compare,
    decode,
    normalize,
    prepare,
    quote,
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


class AnalysisTests(unittest.TestCase):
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
        reports = [row for row in result["reports"] if row["subset"] == "all_hours"]
        self.assertEqual(len(reports), 4)
        self.assertTrue(
            all(row["status_counts"] == reports[0]["status_counts"] for row in reports)
        )
        self.assertTrue(all(row["mean_bps"] == 0 for row in reports))
        self.assertTrue(all(row["block_bootstrap_se_bps"] is None for row in reports))
        self.assertIn("incomplete_window", reports[0]["status_counts"])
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


if __name__ == "__main__":
    unittest.main()
