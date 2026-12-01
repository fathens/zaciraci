import copy
import json
from pathlib import Path
import unittest

from analyze_wbtc_shadow import decode, enable_alignment, own_trade_index, read_archive


class ArchiveTests(unittest.TestCase):
    def test_envelopes_versions_and_missing_time_fixture(self):
        fixture = json.loads(Path(__file__).with_name("envelope_fixture.json").read_text())
        events, diagnostic = read_archive(map(json.dumps, fixture))
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0], events[1])
        self.assertEqual(events[1], events[2])
        self.assertEqual(diagnostic["counts"]["schema_mismatch"], 3)
        self.assertEqual(diagnostic["counts"]["missing_evidence_time"], 1)
        self.assertEqual(diagnostic["dropped_ranges"], [dict(first_line=4, last_line=7)])
        self.assertIsNone(decode(json.dumps(fixture[5])))

    def test_mid_archive_version_loss_is_visible_without_payload(self):
        accepted = dict(schema_version=2, event="worker_started", details={})
        unsupported = dict(schema_version=3, event="SECRET_PAYLOAD", details={"key": "SECRET_KEY"})
        events, diagnostic = read_archive([
            json.dumps(accepted), json.dumps(unsupported), "{", json.dumps(accepted),
        ])
        self.assertEqual(len(events), 2)
        self.assertEqual(diagnostic["counts"]["dropped_records"], 2)
        self.assertEqual(diagnostic["dropped_ranges"], [dict(first_line=2, last_line=3)])
        self.assertNotIn("SECRET", json.dumps(diagnostic))
        self.assertEqual(diagnostic["counts"]["decode_error"], 1)

    def test_invalid_times_and_legacy_metadata_are_distinct(self):
        fixture = json.loads(Path(__file__).with_name("observation_fixture.json").read_text())
        for value in (None, True, "1000", float("nan"), float("inf")):
            changed = copy.deepcopy(fixture)
            changed["details"]["observation"]["observed_at_ms"] = value
            events, diagnostic = read_archive([json.dumps(changed)])
            self.assertEqual(events, [])
            self.assertEqual(diagnostic["counts"]["missing_evidence_observed_at_ms"], 1)
        fixture["details"].pop("scheduled_at_ms")
        fixture["details"].pop("requested_at_ms")
        events, diagnostic = read_archive([json.dumps(fixture)])
        self.assertEqual(len(events), 1)
        self.assertEqual(diagnostic["counts"]["missing_or_invalid_scheduled_at_ms"], 1)
        self.assertNotIn("dropped_records", diagnostic["counts"])

    def test_unavailable_requires_evidence_and_ranges_are_bounded(self):
        bad = json.dumps(dict(schema_version=2, event="market_unavailable", details={}))
        good = json.dumps(dict(schema_version=2, event="worker_started", details={}))
        events, diagnostic = read_archive([bad, good] * 101)
        self.assertEqual(len(events), 101)
        self.assertEqual(len(diagnostic["dropped_ranges"]), 100)
        self.assertEqual(diagnostic["counts"]["omitted_drop_ranges"], 1)
        self.assertEqual(read_archive(["\n"])[0], [])

    def test_receipt_guard_metadata_is_validated(self):
        document = dict(
            sender="bot.near", requested_from_ms=0, requested_until_ms=1000,
            covered_from_ms=0, covered_until_ms=1000,
            completeness_from_ms=-600000, receipt_margin_ms=600000,
            pending_enrichment_count=0, uncertain_enrichment_count=0, isolated_count=0,
            trades=[],
        )
        self.assertEqual(own_trade_index(document), ([], 0, 1))
        for key, value in (("receipt_margin_ms", 0), ("receipt_margin_ms", None),
                           ("completeness_from_ms", -1), ("completeness_from_ms", True)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                own_trade_index({**document, key: value})

    def test_enable_alignment_counts_shared_request_times(self):
        def state(session, at):
            return dict(event="collection_enabled",
                        details=dict(session_id=session, effective_at_ms=at))

        def request(session, at, name="market"):
            return dict(event=name, details=dict(session_id=session, requested_at_ms=at))

        events = [
            state("a", 1000), request("a", 1000),
            state("a", 1000),
            state("a", 61500), request("a", 61000, "market_unavailable"),
            state("b", 1000),
            dict(event="collection_disabled", details=dict(session_id="a", effective_at_ms=1000)),
        ]
        self.assertEqual(
            enable_alignment(events),
            dict(enabled_events=3, aligned_with_request=1, without_matching_request=2),
        )
        self.assertEqual(
            enable_alignment([]),
            dict(enabled_events=0, aligned_with_request=0, without_matching_request=0),
        )


if __name__ == "__main__":
    unittest.main()
