import unittest
import json

from analyze_wbtc_shadow import analyze, compare, decode


class ShadowAnalysisTests(unittest.TestCase):
    def fixture(self):
        registration = dict(created=0, buy=True, input_raw="1000", direct_974=True)
        samples = [dict(observed_at=minute*60, input_raw="1000", output_raw="100" if minute < 45 else "110", session_id="one", strategy_reevaluated=False, within_one_near=True, signal_deviation_bps=20 if minute < 30 else 0) for minute in range(140)]
        return registration, samples

    def test_equal_latency_and_fixed_input(self):
        registration, samples = self.fixture()
        self.assertEqual(compare(registration, samples, 0)["improvement_bps"], 0)
        self.assertAlmostEqual(compare(registration, samples, 120)["improvement_bps"], 1000)
        samples[1]["input_raw"] = "999"
        self.assertEqual(compare(registration, samples, 120)["status"], "input_mismatch")

    def test_censor_gap_reevaluation_and_warmup(self):
        registration, samples = self.fixture()
        self.assertEqual(compare(registration, samples[:10]+samples[20:], 120)["status"], "market_gap")
        samples[5]["strategy_reevaluated"] = True
        self.assertEqual(compare(registration, samples, 120)["status"], "strategy_reevaluation_censored")
        samples[0]["signal_deviation_bps"] = None
        self.assertEqual(compare(registration, samples, 120)["status"], "baseline_warmup")

    def test_empty_report_has_no_fabricated_improvement(self):
        self.assertIsNone(analyze([])["policies"]["120"]["mean_bps"])
        self.assertIsNone(decode('{"msg":"other log"}'))

    def test_report_deduplicates_and_compares_common_orders(self):
        registration, samples = self.fixture()
        events = [dict(event="registered", details={"order_id": "one", **registration}),
                  dict(event="confirmed", order_id="one", details={})]
        events += [dict(event="order_quote", details={"order_id": "one", **sample}) for sample in samples]
        report = analyze(events + events)
        self.assertEqual(report["event_counts"]["registered"], 1)
        self.assertEqual(report["policies"]["120"]["common_order_count"], 1)
        self.assertAlmostEqual(report["policies"]["120"]["common_order_mean_bps"], 1000)
        self.assertEqual(report["policies"]["0"]["mean_bps"], 0)

    def test_restart_size_and_incomplete_are_not_scored(self):
        registration, samples = self.fixture()
        self.assertEqual(compare(registration, samples[:10], 120)["status"], "incomplete_window")
        samples[20]["session_id"] = "two"
        self.assertEqual(compare(registration, samples, 120)["status"], "restart_censored")
        samples[0]["within_one_near"] = False
        self.assertEqual(compare(registration, samples, 120)["status"], "outside_research_size")

    def test_fly_json_wrapper(self):
        event = dict(schema_version=1, event="market", details={})
        wrapper = json.dumps({"message": json.dumps({"shadow_market_event": json.dumps(event)})})
        self.assertEqual(decode(wrapper), event)


if __name__ == "__main__":
    unittest.main()
