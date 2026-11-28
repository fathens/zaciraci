"""Replay hourly virtual orders from raw market observations; no real-order claims."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import json
import math
import random
import statistics

WBTC = "2260fac5e5542a773aa44fbcfedf7c193bc2c599.factory.bridge.near"
NEAR_UNITS = 10**24
WBTC_UNITS = 10**8
BASELINE_BUCKETS = 672
MIN_BASELINE_BUCKETS = 96


def decode(line):
    payload = json.loads(line)
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("message"), str):
        try:
            payload = json.loads(payload["message"])
        except ValueError:
            return None
    if not isinstance(payload, dict):
        return None
    if "shadow_market_event" in payload:
        payload = payload["shadow_market_event"]
        if isinstance(payload, str):
            payload = json.loads(payload)
    if not isinstance(payload, dict):
        return None
    if payload.get("schema_version") == 2 and isinstance(payload.get("details"), dict):
        return payload
    return None


def normalize(raw, max_pool_age=30):
    now = raw["observed_at_ms"] / 1000
    if (
        raw["pool_id"] != 974
        or not 0 <= now - raw["pool_timestamp_ms"] / 1000 <= max_pool_age
    ):
        raise ValueError("pool identity/age")
    pool = raw["pool"]
    tokens = pool["token_account_ids"]
    if (
        pool["pool_kind"] != "SIMPLE_POOL"
        or len(tokens) != 2
        or set(tokens) != {WBTC, "wrap.near"}
    ):
        raise ValueError("pool tokens/kind")
    if len(pool["amounts"]) != 2 or not 0 <= pool["total_fee"] < 10000:
        raise ValueError("pool amounts/fee")
    near_position = tokens.index("wrap.near")
    near_raw = int(pool["amounts"][near_position])
    token_raw = int(pool["amounts"][1 - near_position])
    if not all(0 < amount < 2**128 for amount in (near_raw, token_raw)):
        raise ValueError("reserve range")
    prices = []
    for field, symbol in (("btc", "BTCUSDT"), ("near", "NEARUSDT")):
        sample = raw[field]
        bid, ask = (Decimal(sample["book"][key]) for key in ("bidPrice", "askPrice"))
        if sample["book"]["symbol"] != symbol or not (
            bid.is_finite() and ask.is_finite() and 0 < bid <= ask
        ):
            raise ValueError("book prices/symbol")
        if (
            not 0 <= sample["received_at_ms"] - sample["requested_at_ms"] <= 5000
            or not 0 <= raw["observed_at_ms"] - sample["received_at_ms"] <= 5000
        ):
            raise ValueError("book retrieval age")
        prices.append((bid + ask) / 2)
    fair = prices[0] / prices[1]
    mid = Decimal(near_raw) * WBTC_UNITS / (Decimal(token_raw) * NEAR_UNITS)
    return dict(
        time=now,
        near=near_raw,
        token=token_raw,
        fee=pool["total_fee"],
        deviation=math.log(float(mid / fair)) * 10000,
        relative=None,
    )


def prepare(events, max_pool_age=30):
    observations = {}
    conflicts = set()
    counts = Counter()
    for event in events:
        counts[event["event"]] += 1
        if event["event"] != "market":
            continue
        try:
            sample = normalize(event["details"]["observation"], max_pool_age)
        except (ValueError, KeyError, TypeError, ArithmeticError):
            counts["invalid_observation"] += 1
            continue
        timestamp = sample["time"]
        if timestamp in observations:
            if sample == observations[timestamp]:
                counts["duplicate_observation"] += 1
            else:
                conflicts.add(timestamp)
        else:
            observations[timestamp] = sample
    counts["conflicting_timestamps"] = len(conflicts)
    samples = [
        sample
        for timestamp, sample in sorted(observations.items())
        if timestamp not in conflicts
    ]
    history = deque()
    for sample in samples:
        bucket = int(sample["time"] // 900)
        while history and history[0][0] <= bucket - BASELINE_BUCKETS:
            history.popleft()
        if history and history[-1][0] == bucket:
            history.pop()
        history.append((bucket, sample["deviation"]))
        if len(history) >= MIN_BASELINE_BUCKETS:
            sample["relative"] = sample["deviation"] - statistics.median(
                value for _, value in history
            )
    return samples, dict(counts)


def quote(sample, amount, buy):
    reserve_in, reserve_out = (
        (sample["near"], sample["token"]) if buy else (sample["token"], sample["near"])
    )
    adjusted = amount * (10000 - sample["fee"])
    numerator, denominator = adjusted * reserve_out, reserve_in * 10000 + adjusted
    with localcontext() as context:
        context.prec = 80
        fractional = Decimal(numerator) / Decimal(denominator)
    return numerator // denominator, fractional


def compare(window, size, buy, cap):
    start = window[0]["time"]
    amount_near = int(size * NEAR_UNITS)
    amount = (
        amount_near if buy else amount_near * window[0]["token"] // window[0]["near"]
    )
    release = None
    immediate = None
    for sample in window:
        elapsed = sample["time"] - start
        if immediate is None and elapsed >= 900:
            immediate = quote(sample, amount, buy)
        if release is None:
            relative = sample["relative"]
            if cap and relative is None:
                return dict(status="baseline_warmup")
            if elapsed >= cap * 60 or (
                relative is not None and (1 if buy else -1) * relative <= 10
            ):
                release = sample["time"]
        if (
            release is not None
            and sample["time"] >= release + 900
            and immediate is not None
        ):
            delayed = quote(sample, amount, buy)
            if immediate[0] <= 0 or delayed[0] <= 0:
                return dict(status="zero_rounded_output")
            return dict(
                status="complete",
                improvement_bps=(delayed[0] / immediate[0] - 1) * 10000,
                fractional_improvement_bps=float(
                    (delayed[1] / immediate[1] - 1) * 10000
                ),
                output_unit_bps=10000 / immediate[0],
                wait_minutes=(release - start) / 60,
                input_raw=str(amount),
                immediate_output_raw=str(immediate[0]),
                delayed_output_raw=str(delayed[0]),
            )
    return dict(status="incomplete_execution")


def summarize(rows):
    complete = [row for row in rows if row["status"] == "complete"]
    values = [row["improvement_bps"] for row in complete]
    daily = defaultdict(list)
    for row in complete:
        daily[
            datetime.fromtimestamp(row["time"], timezone.utc).date().isoformat()
        ].append(row["improvement_bps"])
    result = dict(
        status_counts=dict(Counter(row["status"] for row in rows)),
        days=len(daily),
        mean_bps=statistics.mean(values) if values else None,
        median_bps=statistics.median(values) if values else None,
        worst_bps=min(values) if values else None,
        daily_bps={
            day: statistics.mean(numbers) for day, numbers in sorted(daily.items())
        },
        block_bootstrap_se_bps=None,
        block_bootstrap_ci95_bps=None,
        max_output_unit_bps=max(
            (row["output_unit_bps"] for row in complete), default=None
        ),
        max_rounding_difference_bps=max(
            (
                abs(row["improvement_bps"] - row["fractional_improvement_bps"])
                for row in complete
            ),
            default=None,
        ),
    )
    if len(daily) >= 14:
        first, last = (
            datetime.fromisoformat(day).date().toordinal()
            for day in (min(daily), max(daily))
        )
        totals = {
            datetime.fromisoformat(day).date().toordinal(): (sum(numbers), len(numbers))
            for day, numbers in daily.items()
        }
        calendar = [totals.get(day, (0, 0)) for day in range(first, last + 1)]
        rng = random.Random(20261128)
        draws = []
        for _ in range(2000):
            selected = []
            while len(selected) < len(calendar):
                start = rng.randrange(len(calendar))
                selected.extend(
                    calendar[(start + offset) % len(calendar)] for offset in range(3)
                )
            selected = selected[: len(calendar)]
            count = sum(count for _, count in selected)
            if count:
                draws.append(sum(total for total, _ in selected) / count)
        if len(draws) >= 1900:
            draws.sort()
            result["block_bootstrap_se_bps"] = statistics.stdev(draws)
            result["block_bootstrap_ci95_bps"] = [
                draws[int(0.025 * len(draws))],
                draws[min(len(draws) - 1, int(0.975 * len(draws)))],
            ]
    return result


def analyze(
    events,
    sizes=(Decimal(1), Decimal(5), Decimal(10), Decimal(20)),
    window_minutes=150,
    max_pool_age=30,
):
    if window_minutes < 150 or any(not size.is_finite() or size <= 0 for size in sizes):
        raise ValueError("Require a >=150 minute window and positive finite sizes")
    samples, counts = prepare(events, max_pool_age)
    times = [sample["time"] for sample in samples]
    rows = []
    if samples:
        for hour in range(math.ceil(times[0] / 3600), math.floor(times[-1] / 3600) + 1):
            target = hour * 3600
            position = bisect_left(times, target)
            status = None
            if position == len(times) or times[position] - target > 120:
                status = "missing_scheduled_start"
                window = []
            else:
                end = bisect_left(times, times[position] + window_minutes * 60)
                window = samples[position : end + 1]
                if (
                    end == len(times)
                    or times[end] - (times[position] + window_minutes * 60) > 120
                ):
                    status = "incomplete_window"
                elif any(
                    later["time"] - earlier["time"] > 120
                    for earlier, later in zip(window, window[1:])
                ):
                    status = "market_gap"
                elif any(sample["relative"] is None for sample in window):
                    status = "baseline_warmup"
            for size in sizes:
                for buy in (True, False):
                    for cap in (0, 30, 60, 120):
                        outcome = (
                            dict(status=status)
                            if status
                            else compare(window, size, buy, cap)
                        )
                        rows.append(
                            dict(
                                time=target,
                                size_near=str(size),
                                side="buy" if buy else "sell",
                                cap_minutes=cap,
                                **outcome,
                            )
                        )
    groups = defaultdict(list)
    for row in rows:
        groups[(row["size_near"], row["cap_minutes"])].append(row)
    reports = []
    for (size, cap), selected in groups.items():
        for subset in ("all_hours", "near_00utc"):
            group = (
                selected
                if subset == "all_hours"
                else [
                    row
                    for row in selected
                    if datetime.fromtimestamp(row["time"], timezone.utc).hour
                    in (23, 0, 1)
                ]
            )
            reports.append(
                dict(size_near=size, cap_minutes=cap, subset=subset, **summarize(group))
            )
    return dict(
        schema_version=2,
        observation_counts=counts,
        valid_observations=len(samples),
        window_minutes=window_minutes,
        max_pool_age_seconds=max_pool_age,
        reports=reports,
        orders=rows,
        limitations=[
            "Hourly synthetic orders; no match to actual orders, expiry, fills or portfolio opportunity cost",
            "Same >=150 minute eligibility window for every cap; censor counts are retained",
            "Overlapping orders are not independent; uncertainty uses circular three-calendar-day blocks, minimum 14 observed days",
            "Integer output plus fractional diagnostic; size sweeps do not prove available capacity",
            "Observed reserves include all real trades; hypothetical orders do not change the reserve path",
            "Book retrieval timestamps are not exchange event timestamps; reference skew and staleness remain possible",
            "Parameter sweeps are exploratory and require a new frozen holdout",
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+")
    parser.add_argument("--sizes", default="1,5,10,20")
    parser.add_argument("--window-minutes", type=int, default=150)
    parser.add_argument("--max-pool-age", type=int, default=30)
    args = parser.parse_args()
    events = []
    for path in args.logs:
        with open(path) as handle:
            for line in handle:
                if line.strip():
                    event = decode(line)
                    if event is not None:
                        events.append(event)
    sizes = tuple(Decimal(size) for size in args.sizes.split(","))
    print(
        json.dumps(
            analyze(events, sizes, args.window_minutes, args.max_pool_age),
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
