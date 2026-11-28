"""Compare fixed-input shadow quotes from exported JSON application logs."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import statistics


def decode(line):
    payload = json.loads(line)
    if "message" in payload and isinstance(payload["message"], str):
        try:
            nested = json.loads(payload["message"])
        except ValueError:
            return None
        if isinstance(nested, dict):
            payload = nested
    for field in ("shadow_event", "shadow_market_event"):
        if field in payload:
            value = payload[field]
            return json.loads(value) if isinstance(value, str) else value
    if payload.get("schema_version") == 1 and "event" in payload:
        return payload
    return None


def compare(registration, samples, maximum_wait):
    samples = sorted(samples, key=lambda sample: sample["observed_at"])
    if not samples or samples[0]["observed_at"] - registration["created"] > 120:
        return {"status": "missing_initial_observation"}
    if samples[0]["observed_at"] < registration["created"]:
        return {"status": "observation_before_order"}
    if not samples[0].get("within_one_near", False):
        return {"status": "outside_research_size"}
    if any(str(sample["input_raw"]) != str(registration["input_raw"]) for sample in samples):
        return {"status": "input_mismatch"}
    if any(sample["session_id"] != samples[0]["session_id"] for sample in samples):
        return {"status": "restart_censored"}
    start = samples[0]["observed_at"]
    direction = 1 if registration["buy"] else -1
    release = None
    baseline = None
    previous = start
    for sample in samples:
        now = sample["observed_at"]
        if now - previous > 120:
            return {"status": "market_gap"}
        previous = now
        if sample["strategy_reevaluated"]:
            return {"status": "strategy_reevaluation_censored"}
        if baseline is None and now >= start + 900:
            baseline = int(sample["output_raw"])
        if release is None:
            deviation = sample["signal_deviation_bps"]
            if maximum_wait and deviation is None:
                return {"status": "baseline_warmup"}
            if now >= start + maximum_wait * 60 or direction * deviation <= 10:
                release = now
        if release is not None and now >= release + 900 and baseline is not None:
            if baseline <= 0:
                return {"status": "zero_output"}
            return {"status": "complete", "improvement_bps": (int(sample["output_raw"]) / baseline - 1) * 10000,
                    "wait_seconds": release-start, "decision_at": start,
                    "baseline_output_raw": str(baseline), "delayed_output_raw": sample["output_raw"]}
    return {"status": "incomplete_window"}


def analyze(events):
    orders = defaultdict(lambda: {"samples": [], "confirmed": False})
    counts = Counter()
    seen = set()
    for event in events:
        key = json.dumps(event, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        counts[event["event"]] += 1
        details = event["details"]
        identifier = event.get("order_id", details.get("order_id"))
        if not identifier:
            continue
        order = orders[identifier]
        if event["event"] == "registered":
            order["registration"] = details
        elif event["event"] == "order_quote":
            order["samples"].append(details)
        elif event["event"] == "confirmed":
            order["confirmed"] = True
    rows = []
    for identifier, order in orders.items():
        registration = order.get("registration")
        for cap in (0, 30, 60, 120):
            if registration is None:
                result = {"status": "missing_registration"}
            elif not registration["direct_974"]:
                result = {"status": "different_route"}
            elif not order["confirmed"]:
                result = {"status": "original_confirmation_missing"}
            else:
                result = compare(registration, order["samples"], cap)
            rows.append({"order_id": identifier, "maximum_wait_minutes": cap, **result})
    summaries = {}
    complete_ids = {cap: {row["order_id"] for row in rows if row["maximum_wait_minutes"] == cap and row["status"] == "complete"} for cap in (0,30,60,120)}
    common_ids = set.intersection(*complete_ids.values())
    for cap in (0, 30, 60, 120):
        selected = [row for row in rows if row["maximum_wait_minutes"] == cap]
        complete = [row for row in selected if row["status"] == "complete"]
        daily = defaultdict(list)
        for row in complete:
            day = datetime.fromtimestamp(row["decision_at"], timezone.utc).date().isoformat()
            daily[day].append(row["improvement_bps"])
        values = [row["improvement_bps"] for row in complete]
        common = [row["improvement_bps"] for row in complete if row["order_id"] in common_ids]
        summaries[str(cap)] = {"status_counts": dict(Counter(row["status"] for row in selected)),
            "mean_bps": statistics.mean(values) if values else None,
            "worst_bps": min(values) if values else None,
            "common_order_count": len(common), "common_order_mean_bps": statistics.mean(common) if common else None,
            "daily_bps": {day: statistics.mean(numbers) for day, numbers in daily.items()}}
    return {"event_counts": dict(counts), "policies": summaries, "orders": rows,
            "limitations": ["Counterfactual pool quotes, not executed shadow orders; gas and market response excluded", "Decision at first fresh observation; equal 15-minute modeled execution latency", "Strategy reevaluation censors observations; this is not an explicit signal expiry", "First 96 distinct 15-minute buckets are baseline warmup; restart starts warmup again", "Only confirmed original direct pool 974 orders are compared; route, gap and incomplete counts remain visible"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+")
    args = parser.parse_args()
    events = []
    for path in args.logs:
        with open(path) as handle:
            for line in handle:
                if line.strip():
                    event = decode(line)
                    if event is not None:
                        events.append(event)
    print(json.dumps(analyze(events), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
