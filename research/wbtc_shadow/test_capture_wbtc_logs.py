import json
import unittest
from pathlib import Path

from analyze_wbtc_shadow import decode
from capture_wbtc_logs import RECORD_LIMIT, records

FIXTURES = Path(__file__).parent


def event():
    return json.loads((FIXTURES / "observation_fixture.json").read_text())


def entry(message):
    return {
        "level": "info",
        "instance": "080e447be25658",
        "message": message,
        "meta": {"Event": {"Provider": "app"}, "Error": {"Code": 0}},
    }


def wrapped(payload):
    return json.dumps(
        {"msg": "wbtc market research", "shadow_market_event": json.dumps(payload)}
    )


def pretty(value):
    return [line + "\n" for line in json.dumps(value, indent=4).split("\n")]


def decoded(lines):
    result = []
    for record in records(lines):
        try:
            result.append(decode(record, strict=True, require_wrapper=True))
        except ValueError:
            result.append("error")
    return result


class RecordTests(unittest.TestCase):
    def test_pretty_printed_entries_are_reassembled(self):
        payload = event()
        lines = (
            pretty(entry("plain text"))
            + ["\n"]
            + pretty(entry(wrapped(payload)))
            + pretty(entry(json.dumps({"msg": "other"})))
        )
        self.assertEqual(decoded(lines), [None, payload, None])

    def test_compact_entries_remain_supported(self):
        payload = event()
        lines = [
            json.dumps(entry(wrapped(payload))) + "\n",
            "\n",
            wrapped(payload) + "\n",
        ]
        self.assertEqual(decoded(lines), [payload, payload])

    def test_truncated_entry_is_an_error_and_does_not_hide_the_next(self):
        payload = event()
        lines = pretty(entry(wrapped(payload)))[:3] + pretty(entry(wrapped(payload)))
        self.assertEqual(decoded(lines), ["error", payload])
        self.assertEqual(decoded(pretty(entry(wrapped(payload)))[:3]), ["error"])

    def test_oversized_entry_is_bounded_and_counted_once(self):
        payload = event()
        lines = pretty(entry("x" * (RECORD_LIMIT + 1))) + pretty(
            entry(wrapped(payload))
        )
        emitted = list(records(lines))
        self.assertEqual(len(emitted), 2)
        self.assertEqual(decoded(lines), ["error", payload])
        many = ["{\n"] + ['    "k": 1,\n'] * RECORD_LIMIT + ["}\n"]
        (only,) = records(many)
        self.assertLess(len(only), 2 * RECORD_LIMIT)


if __name__ == "__main__":
    unittest.main()
