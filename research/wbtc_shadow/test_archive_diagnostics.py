import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from analyze_wbtc_shadow import (
    decode,
    enable_alignment,
    own_trade_index,
    read_archive,
    read_archive_file,
)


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

    def test_enable_alignment_explains_or_flags_every_enable(self):
        def state(session, at, name="collection_enabled"):
            return dict(event=name, details=dict(session_id=session, effective_at_ms=at))

        def request(session, at, name="market"):
            return dict(event=name, details=dict(session_id=session, requested_at_ms=at))

        aligned = [state("a", 1000), request("a", 1000), state("a", 1000)]
        same_tick = [state("b", 1000), state("b", 1400, "collection_disabled"),
                     request("b", 61000)]
        # The collector never emits an enable after a request: unexplained.
        late = [request("c", 61000, "market_unavailable"), state("c", 61500),
                request("c", 121000)]
        lost = [state("d", 1000)]
        other_session = [state("e", 1000), request("f", 1000)]
        self.assertEqual(
            enable_alignment(aligned + same_tick + late + lost + other_session),
            dict(enabled_events=5, aligned_with_request=1,
                 disabled_within_same_tick=1, unexplained=3),
        )
        self.assertEqual(
            enable_alignment([]),
            dict(enabled_events=0, aligned_with_request=0,
                 disabled_within_same_tick=0, unexplained=0),
        )

    def test_unknown_events_are_dropped_and_capture_markers_accepted(self):
        def line(name, details=None):
            return json.dumps(dict(schema_version=2, event=name, details=details or {}))

        known = [line("worker_started"), line("worker_failed"), line("worker_skipped"),
                 line("archive_disconnected", dict(exit_code=0, decode_errors=0))]
        events, diagnostic = read_archive(known + [line("collection_paused_typo")])
        self.assertEqual([event["event"] for event in events],
                         ["worker_started", "worker_failed", "worker_skipped",
                          "archive_disconnected"])
        self.assertEqual(diagnostic["counts"]["unknown_event"], 1)
        self.assertEqual(diagnostic["counts"]["dropped_records"], 1)
        self.assertEqual(diagnostic["dropped_ranges"], [dict(first_line=5, last_line=5)])
        self.assertEqual(diagnostic["counts"]["capture_disconnects"], 1)
        self.assertEqual(diagnostic["counts"]["capture_decode_errors"], 0)
        self.assertNotIn("capture_nonzero_exits", diagnostic["counts"])

    def test_capture_losses_are_counted_from_disconnect_markers(self):
        def marker(**details):
            return json.dumps(dict(schema_version=2, event="archive_disconnected",
                                   details=details))

        events, diagnostic = read_archive([
            marker(exit_code=1, decode_errors=5),
            marker(exit_code=0, decode_errors=2),
            marker(exit_code=0),
            marker(exit_code=0, decode_errors=True),
        ])
        self.assertEqual(len(events), 4)
        self.assertEqual(diagnostic["counts"]["capture_disconnects"], 4)
        self.assertEqual(diagnostic["counts"]["capture_decode_errors"], 7)
        self.assertEqual(diagnostic["counts"]["capture_decode_errors_unknown"], 2)
        self.assertEqual(diagnostic["counts"]["capture_nonzero_exits"], 1)

    def test_huge_integers_are_classified_not_raised(self):
        huge = int("9" * 400)
        lines = [
            json.dumps(dict(schema_version=2, event="collection_enabled",
                            details=dict(session_id="s", effective_at_ms=huge))),
            json.dumps(dict(schema_version=2, event="collection_enabled",
                            details=dict(session_id="s", effective_at_ms=True))),
            json.dumps(dict(schema_version=huge, event="market", details={})),
        ]
        lines.append(json.dumps(dict(schema_version=2, event="collection_enabled",
                                     details=dict(session_id="s", effective_at_ms=2**53))))
        events, diagnostic = read_archive(lines)
        self.assertEqual(events, [])
        self.assertEqual(diagnostic["counts"]["missing_evidence_time"], 3)
        self.assertEqual(diagnostic["counts"]["schema_mismatch"], 1)
        self.assertEqual(diagnostic["counts"]["dropped_records"], 4)
        for bound in (huge, float("1e300")):
            with self.subTest(bound=bound), self.assertRaises(ValueError):
                own_trade_index(dict(sender="bot.near", requested_from_ms=bound,
                                     requested_until_ms=bound, trades=[]))
        document = dict(sender="bot.near", covered_from_ms=0, covered_until_ms=1000,
                        pending_enrichment_count=0, uncertain_enrichment_count=0,
                        isolated_count=0,
                        trades=[dict(sender="bot.near", timestamp_ms=True, pools=[974])])
        with self.assertRaises(ValueError):
            own_trade_index(document)

    def test_dropped_range_ends_at_last_dropped_record(self):
        _, diagnostic = read_archive(["{", "", "", "{", "", ""])
        self.assertEqual(diagnostic["dropped_ranges"], [dict(first_line=1, last_line=4)])

    def test_file_reader_splits_only_on_newline(self):
        record = dict(schema_version=2, event="market_unavailable",
                      details=dict(session_id="s", scheduled_at_ms=1, requested_at_ms=1,
                                   error="left\u2028right\x0bend"))
        text = json.dumps(record, ensure_ascii=False) + "\r\n" + json.dumps(record) + "\n"
        self.assertIn("\u2028", text)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "archive.jsonl"
            path.write_bytes(text.encode())
            events, diagnostic, digest = read_archive_file(path)
        self.assertEqual(len(events), 2)
        self.assertNotIn("dropped_records", diagnostic["counts"])
        self.assertEqual(digest, hashlib.sha256(text.encode()).hexdigest())


if __name__ == "__main__":
    unittest.main()
