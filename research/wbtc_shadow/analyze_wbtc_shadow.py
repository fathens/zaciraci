"""Replay hourly virtual orders from raw market observations; no real-order claims."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import hashlib
import json
import math
from pathlib import Path
import random
import statistics

WBTC = "2260fac5e5542a773aa44fbcfedf7c193bc2c599.factory.bridge.near"
NEAR_UNITS = 10**24
WBTC_UNITS = 10**8
BASELINE_BUCKETS = 672
MIN_BASELINE_BUCKETS = 96


def decode(line, strict=False, require_wrapper=False):
    try:
        return decode_payload(line, require_wrapper)
    except (ValueError, TypeError, RecursionError):
        if strict:
            raise
        return None


def unwrap_payload(line, require_wrapper=False):
    if len(line) > 65536:
        raise ValueError("Log line exceeds size limit")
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
    if require_wrapper and "shadow_market_event" not in payload:
        return None
    if "shadow_market_event" in payload:
        payload = payload["shadow_market_event"]
        if isinstance(payload, str):
            payload = json.loads(payload)
    if not isinstance(payload, dict):
        return None
    return payload


def decode_payload(line, require_wrapper=False):
    payload = unwrap_payload(line, require_wrapper)
    if payload is None:
        return None
    if (
        type(payload.get("schema_version")) is int
        and payload["schema_version"] == 2
        and isinstance(payload.get("details"), dict)
        and isinstance(payload.get("event"), str)
    ):
        if (
            len(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
                    "utf-8"
                )
            )
            > 8192
        ):
            raise ValueError("Research event exceeds size limit")
        return payload
    return None


# Frozen analysis constants (see ANALYSIS_PLAN.md). compare_lookbacks imports these.
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 20261128
BOOTSTRAP_BLOCK_DAYS = 3
MIN_VALID_DRAWS = 1900
MIN_OBSERVED_DAYS = 14
LONGEST_LOOKBACK_MINUTES = 1440
RECEIPT_MARGIN_MS = 600000
KNOWN_EVENTS = frozenset(
    (
        "collection_enabled", "collection_disabled",
        "market", "market_rejected", "market_unavailable",
        "worker_started", "worker_failed", "worker_skipped",
        "archive_disconnected",
    )
)
OBSERVATION_EVENTS = ("market", "market_rejected", "market_unavailable")


def is_number(value):
    """True for a real int or finite float of ordinary magnitude.

    Excludes bools and anything beyond 2**53, which no timestamp or bound here
    can reach and which would overflow or lose precision in float arithmetic.
    """
    return (
        type(value) is int or (type(value) is float and math.isfinite(value))
    ) and abs(value) < 2**53


def percentile_interval(sorted_draws):
    count = len(sorted_draws)
    return [
        sorted_draws[int(0.025 * count)],
        sorted_draws[min(count - 1, int(0.975 * count))],
    ]


def read_archive_file(path):
    """Read one archive file; both CLIs use this so they split lines identically.

    Only "\n" separates records. str.splitlines() would also split on U+2028 and
    other separators that may appear unescaped inside a JSON string.
    """
    data = Path(path).read_bytes()
    events, diagnostic = read_archive(
        data.decode("utf-8", errors="replace").split("\n")
    )
    return events, diagnostic, hashlib.sha256(data).hexdigest()


def read_archive(lines):
    counts = Counter()
    events, dropped_ranges = [], []
    run_start = run_end = None

    def close_run():
        nonlocal run_start, run_end
        if run_start is None:
            return
        counts["dropped_ranges"] += 1
        if len(dropped_ranges) < 100:
            dropped_ranges.append(dict(first_line=run_start, last_line=run_end))
        else:
            counts["omitted_drop_ranges"] += 1
        run_start = run_end = None

    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        counts["nonblank_records"] += 1
        reason = None
        try:
            payload = unwrap_payload(line)
            if not isinstance(payload, dict) or "schema_version" not in payload:
                reason = "invalid_envelope"
            elif type(payload["schema_version"]) is not int or payload["schema_version"] != 2:
                reason = "schema_mismatch"
            else:
                payload = decode_payload(line)
                if payload is None:
                    reason = "invalid_envelope"
                elif payload["event"] not in KNOWN_EVENTS:
                    reason = "unknown_event"
        except (ValueError, TypeError, RecursionError, OverflowError):
            reason = "decode_error"
        if reason is None:
            name, details = payload["event"], payload["details"]
            fields = {}
            if name == "archive_disconnected":
                # Capture-side marker: entries it could not decode never reached
                # the archive, so they are reported for review, not hidden.
                counts["capture_disconnects"] += 1
                errors = details.get("decode_errors")
                if type(errors) is not int or errors < 0:
                    counts["capture_decode_errors_unknown"] += 1
                else:
                    counts["capture_decode_errors"] += errors
                if details.get("exit_code") != 0:
                    counts["capture_nonzero_exits"] += 1
            if name in ("collection_enabled", "collection_disabled"):
                fields["effective_at_ms"] = details.get("effective_at_ms")
            elif name in OBSERVATION_EVENTS:
                for field in ("scheduled_at_ms", "requested_at_ms"):
                    if not is_number(details.get(field)):
                        counts["missing_or_invalid_" + field] += 1
                observation = details.get("observation")
                if isinstance(observation, dict):
                    fields["observed_at_ms"] = observation.get("observed_at_ms")
                else:
                    fields["requested_at_ms"] = details.get("requested_at_ms")
            for field, value in fields.items():
                if not is_number(value):
                    counts["missing_evidence_" + field] += 1
                    reason = "missing_evidence_time"
        if reason is not None:
            counts[reason] += 1
            counts["dropped_records"] += 1
            if run_start is None:
                run_start = number
            run_end = number
        else:
            close_run()
            events.append(payload)
            counts["accepted_records"] += 1
    close_run()
    return events, dict(counts=dict(counts), dropped_ranges=dropped_ranges)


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
    spreads = []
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
        spreads.append(float((ask - bid) / prices[-1] * 10000))
    fair = prices[0] / prices[1]
    mid = Decimal(near_raw) * WBTC_UNITS / (Decimal(token_raw) * NEAR_UNITS)
    fair_float = float(fair)
    deviation = math.log(float(mid / fair)) * 10000
    if not math.isfinite(fair_float) or fair_float <= 0 or not math.isfinite(deviation):
        raise ValueError("Non-finite derived price")
    return dict(
        time=now,
        near=near_raw,
        token=token_raw,
        fee=pool["total_fee"],
        deviation=deviation,
        relative=None,
        fair=fair_float,
        pool_age_seconds=(raw["observed_at_ms"] - raw["pool_timestamp_ms"]) / 1000,
        btc_spread_bps=spreads[0],
        near_spread_bps=spreads[1],
    )


def prepare(events, max_pool_age=30):
    observations = {}
    conflicts = set()
    counts = Counter()
    for event in events:
        counts[event["event"]] += 1
        if event["event"] not in ("market", "market_rejected"):
            continue
        if event["event"] == "market_rejected":
            counts["rejected:" + str(event["details"].get("reason", "unknown"))] += 1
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
    immediate_fair = None
    for sample in window:
        elapsed = sample["time"] - start
        if immediate is None and elapsed >= 900:
            immediate = quote(sample, amount, buy)
            immediate_fair = sample.get("fair")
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
                drift_adjusted_bps=(
                    (
                        math.log(float(delayed[1] / immediate[1]))
                        - (-1 if buy else 1) * math.log(sample["fair"] / immediate_fair)
                    )
                    * 10000
                    if immediate_fair is not None and sample.get("fair") is not None
                    else None
                ),
            )
    return dict(status="incomplete_execution")


def sign_label(relative):
    if relative is None:
        return "unknown"
    return "positive" if relative > 0 else "negative" if relative < 0 else "zero"


def censoring_breakdown(rows):
    groups = defaultdict(Counter)
    for row in rows:
        key = (row["relative_sign"], row["relative_bin"], row["relative_source"])
        groups[key][row["status"]] += 1
    result = []
    for (sign, relative_bin, source), counts in sorted(groups.items()):
        total = sum(counts.values())
        excluded = total - counts.get("complete", 0)
        result.append(
            dict(
                relative_sign=sign,
                absolute_relative_bin=relative_bin,
                relative_source=source,
                total=total,
                excluded=excluded,
                rate=excluded / total,
                status_counts=dict(sorted(counts.items())),
            )
        )
    return result


def summarize(rows, value_key="improvement_bps"):
    complete = [
        row
        for row in rows
        if row["status"] == "complete" and row.get(value_key) is not None
    ]
    values = [row[value_key] for row in complete]
    daily = defaultdict(list)
    for row in complete:
        daily[
            datetime.fromtimestamp(row["time"], timezone.utc).date().isoformat()
        ].append(row[value_key])
    result = dict(
        status_counts=dict(Counter(row["status"] for row in rows)),
        days=len(daily),
        nominal_three_day_blocks=len(daily) / 3,
        uncertainty_note="Exploratory three-day block percentile interval; few blocks, not guaranteed coverage",
        mean_drift_adjusted_bps=statistics.mean(
            row["drift_adjusted_bps"]
            for row in complete
            if row.get("drift_adjusted_bps") is not None
        )
        if any(row.get("drift_adjusted_bps") is not None for row in complete)
        else None,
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
    if len(daily) >= MIN_OBSERVED_DAYS:
        first, last = (
            datetime.fromisoformat(day).date().toordinal()
            for day in (min(daily), max(daily))
        )
        totals = {
            datetime.fromisoformat(day).date().toordinal(): (sum(numbers), len(numbers))
            for day, numbers in daily.items()
        }
        calendar = [totals.get(day, (0, 0)) for day in range(first, last + 1)]
        rng = random.Random(BOOTSTRAP_SEED)
        draws = []
        for _ in range(BOOTSTRAP_DRAWS):
            selected = []
            while len(selected) < len(calendar):
                start = rng.randrange(len(calendar))
                selected.extend(
                    calendar[(start + offset) % len(calendar)]
                    for offset in range(BOOTSTRAP_BLOCK_DAYS)
                )
            selected = selected[: len(calendar)]
            count = sum(count for _, count in selected)
            if count:
                draws.append(sum(total for total, _ in selected) / count)
        if len(draws) >= MIN_VALID_DRAWS:
            draws.sort()
            result["block_bootstrap_se_bps"] = statistics.stdev(draws)
            result["block_bootstrap_ci95_bps"] = percentile_interval(draws)
    return result


def own_trade_index(document):
    if document is None:
        return [], None, None
    sender = document["sender"]
    start = document.get("requested_from_ms", document.get("covered_from_ms"))
    end = document.get("requested_until_ms", document.get("covered_until_ms"))
    if not is_number(start) or not is_number(end):
        raise ValueError("Invalid own-trade export bounds")
    guarded = "completeness_from_ms" in document or "receipt_margin_ms" in document
    if guarded:
        guard = document.get("completeness_from_ms")
        margin = document.get("receipt_margin_ms")
        if (
            not is_number(guard)
            or not is_number(margin)
            or margin < RECEIPT_MARGIN_MS
            or guard != start - margin
        ):
            raise ValueError("Invalid receipt completeness guard")
    start, end = start / 1000, end / 1000
    pending = document.get("pending_enrichment_count")
    uncertain = document.get("uncertain_enrichment_count")
    isolated = document.get("isolated_count")
    for count in (pending, uncertain, isolated):
        if count is not None and (type(count) is not int or count < 0):
            raise ValueError("Invalid enrichment count")
    if (
        not isinstance(sender, str)
        or not sender
        or not math.isfinite(start)
        or not math.isfinite(end)
        or start > end
    ):
        raise ValueError("Invalid own-trade sender or coverage")
    timestamps = []
    for trade in document["trades"]:
        if not is_number(trade["timestamp_ms"]):
            raise ValueError("Invalid own-trade timestamp")
        timestamp = trade["timestamp_ms"] / 1000
        if not start <= timestamp <= end:
            raise ValueError("Own trade outside declared coverage")
        if not isinstance(trade["pools"], list) or not all(
            type(pool) is int for pool in trade["pools"]
        ):
            raise ValueError("Own-trade pools must be integer IDs")
        if trade["sender"] == sender and 974 in trade["pools"]:
            timestamps.append(timestamp)
    covered_start, covered_end = (
        document.get("covered_from_ms"),
        document.get("covered_until_ms"),
    )
    # Absence needs zero completeness counts and the receipt guard; an export
    # without the guard still establishes presence of the trades it lists.
    if (
        any(count != 0 for count in (pending, uncertain, isolated))
        or covered_start is None
        or covered_end is None
        or not guarded
    ):
        return sorted(timestamps), None, None
    if not is_number(covered_start) or not is_number(covered_end):
        raise ValueError("Invalid own-trade coverage bounds")
    covered_start, covered_end = covered_start / 1000, covered_end / 1000
    if not start <= covered_start <= covered_end <= end:
        raise ValueError("Coverage outside requested export interval")
    return sorted(timestamps), covered_start, covered_end


def evidence_time(item):
    details = item["details"]
    if item["event"] in ("collection_enabled", "collection_disabled"):
        return details.get("effective_at_ms")
    observation = details.get("observation")
    observed = (
        observation.get("observed_at_ms") if isinstance(observation, dict) else None
    )
    # Scheduled time can precede enablement; evidence must use actual observation/request time.
    return (
        observed
        if observed is not None
        else details.get("requested_at_ms", details.get("scheduled_at_ms"))
    )


def schedule_time(item):
    details = item["details"]
    scheduled = details.get("scheduled_at_ms")
    if scheduled is not None:
        return scheduled
    observation = details.get("observation")
    return observation.get("observed_at_ms") if isinstance(observation, dict) else None


def collection_timeline(events):
    evidence = []
    diagnostics = dict(
        disabled_conflicts=0,
        sessions_missing_initial_state=0,
        unterminated_disabled_intervals=0,
        disabled_session_resets=0,
        events_without_session_id=0,
    )
    for event in events:
        name = event["event"]
        state_event = name in ("collection_enabled", "collection_disabled")
        if not state_event and name not in (
            "market",
            "market_rejected",
            "market_unavailable",
        ):
            continue
        details = event["details"]
        timestamp = evidence_time(event)
        if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
            if state_event:
                raise ValueError("Invalid collection transition timestamp")
            continue
        session = details.get("session_id")
        if not isinstance(session, str) or not session:
            session = ""
            diagnostics["events_without_session_id"] += 1
        evidence.append((timestamp / 1000, 0 if state_event else 1, session, name))
    intervals = []
    disabled_since = None
    seen_sessions = set()
    current_session = None
    for timestamp, _, session, name in sorted(set(evidence)):
        state_event = name in ("collection_enabled", "collection_disabled")
        if session not in seen_sessions:
            seen_sessions.add(session)
            if not state_event:
                diagnostics["sessions_missing_initial_state"] += 1
        if (
            session != current_session
            and not state_event
            and disabled_since is not None
        ):
            intervals.append((disabled_since, timestamp))
            disabled_since = None
            diagnostics["disabled_session_resets"] += 1
        current_session = session
        if name == "collection_enabled" and disabled_since is not None:
            intervals.append((disabled_since, timestamp))
            disabled_since = None
        elif name == "collection_disabled" and disabled_since is None:
            disabled_since = timestamp
        elif (
            name in ("market", "market_rejected", "market_unavailable")
            and disabled_since is not None
        ):
            intervals.append((disabled_since, timestamp))
            disabled_since = None
            diagnostics["disabled_conflicts"] += 1
    if disabled_since is not None:
        intervals.append((disabled_since, math.inf))
        diagnostics["unterminated_disabled_intervals"] += 1
    return intervals, diagnostics


def enable_alignment(events):
    """Check that enable transitions share their time with an observation request.

    The collector emits `collection_enabled` only at the start of a tick, with
    that tick's requested_at_ms, and then emits the tick's observation with the
    same value. The only legitimate enable without such an observation is one
    whose tick ended disabled, which leaves a `collection_disabled` as the next
    event of that session. Anything else is unexplained: a broken contract or
    lost archive records. Unexplained enables withhold inference.
    """
    sessions = defaultdict(set)
    for event in events:
        name, details = event.get("event"), event["details"]
        if name in OBSERVATION_EVENTS:
            moment = details.get("requested_at_ms")
        elif name in ("collection_enabled", "collection_disabled"):
            moment = details.get("effective_at_ms")
        else:
            continue
        if is_number(moment):
            sessions[details.get("session_id")].add((moment, name))
    result = dict(
        enabled_events=0, aligned_with_request=0, disabled_within_same_tick=0, unexplained=0
    )
    for timeline in sessions.values():
        ordered = sorted(timeline)
        for moment, name in ordered:
            if name != "collection_enabled":
                continue
            result["enabled_events"] += 1
            if any((moment, other) in timeline for other in OBSERVATION_EVENTS):
                result["aligned_with_request"] += 1
                continue
            later = [item for item in ordered if item[0] > moment]
            if later and later[0][1] == "collection_disabled":
                result["disabled_within_same_tick"] += 1
            else:
                result["unexplained"] += 1
    return result


def analyze(
    events,
    sizes=(Decimal(1), Decimal(5), Decimal(10), Decimal(20)),
    window_minutes=150,
    max_pool_age=30,
    max_gap=180,
    own_trades=None,
    own_lookback_minutes=120,
    experiment_start=None,
    experiment_end=None,
    input_diagnostics=None,
):
    if (experiment_start is None) != (experiment_end is None) or (
        experiment_start is not None
        and (
            not is_number(experiment_start)
            or not is_number(experiment_end)
            or experiment_start >= experiment_end
        )
    ):
        raise ValueError("Require both finite ordered experiment bounds")
    if (
        window_minutes < 150
        or not math.isfinite(max_gap)
        or max_gap <= 0
        or not math.isfinite(max_pool_age)
        or max_pool_age < 0
        or not math.isfinite(own_lookback_minutes)
        or own_lookback_minutes < 0
        or any(not size.is_finite() or size <= 0 for size in sizes)
    ):
        raise ValueError("Require a >=150 minute window and positive finite sizes")
    events = list(events)
    samples, counts = prepare(events, max_pool_age)
    own_times, covered_from, covered_until = own_trade_index(own_trades)
    disabled, collection_diagnostics = collection_timeline(events)
    disabled_windows = 0
    boundary_windows = 0
    schedule_times = []
    for item in events:
        if item.get("event") not in ("market", "market_rejected", "market_unavailable"):
            continue
        schedule_times.append(schedule_time(item))
    schedule_times = [
        value / 1000
        for value in schedule_times
        if isinstance(value, (int, float)) and math.isfinite(value)
    ]
    times = [sample["time"] for sample in samples]
    rows = []
    if schedule_times or experiment_start is not None:
        for hour in range(
            math.ceil((experiment_start if experiment_start is not None
                       else min(schedule_times)) / 3600),
            math.floor((experiment_end if experiment_end is not None
                        else max(schedule_times)) / 3600) + 1,
        ):
            target = hour * 3600
            if any(start <= target < end for start, end in disabled):
                disabled_windows += 1
                continue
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
                    later["time"] - earlier["time"] > max_gap
                    for earlier, later in zip(window, window[1:])
                ):
                    status = "market_gap"
                elif any(sample["relative"] is None for sample in window):
                    status = "baseline_warmup"
            start = window[0]["time"] if window else target
            finish = start + window_minutes * 60 + 120
            # Judged from the scheduled target with the full start tolerance, so the
            # experiment population does not depend on when a sample happened to arrive.
            if (
                experiment_end is not None
                and target + 120 + window_minutes * 60 + 120 > experiment_end
            ):
                boundary_windows += 1
                continue
            if any(
                disabled_start <= finish and disabled_end > target
                for disabled_start, disabled_end in disabled
            ):
                disabled_windows += 1
                continue
            own_start = start - own_lookback_minutes * 60
            own_status = "unknown"
            if any(own_start <= timestamp <= finish for timestamp in own_times):
                own_status = "present"
            elif (
                covered_from is not None
                and covered_from <= own_start
                and covered_until >= finish
            ):
                own_status = "absent_in_covered_window"
            relative = window[0].get("relative") if window else None
            relative_source = (
                "initial_observation" if relative is not None else "unknown"
            )
            relative_age_seconds = None
            if not window:
                previous_position = bisect_left(times, target) - 1
                if previous_position >= 0 and target - times[previous_position] <= 900:
                    relative = samples[previous_position]["relative"]
                    if relative is not None:
                        relative_source = "prior_observation_proxy"
                        relative_age_seconds = target - times[previous_position]
            relative_bin = (
                "unknown"
                if relative is None
                else "0-10"
                if abs(relative) <= 10
                else "10-30"
                if abs(relative) <= 30
                else ">30"
            )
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
                                window_start=start,
                                window_end=finish,
                                longest_lookback_covered=(
                                    covered_from is not None
                                    and covered_from <= start - LONGEST_LOOKBACK_MINUTES * 60
                                    and covered_until >= finish
                                ),
                                size_near=str(size),
                                side="buy" if buy else "sell",
                                cap_minutes=cap,
                                own_trade_status=own_status,
                                relative_bin=relative_bin,
                                relative_sign=sign_label(relative),
                                relative_source=relative_source,
                                relative_proxy_age_seconds=relative_age_seconds,
                                **outcome,
                            )
                        )
    groups = defaultdict(list)
    for row in rows:
        groups[(row["size_near"], row["cap_minutes"], row["side"])].append(row)
    reports = []
    for (size, cap, side), selected in groups.items():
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
            for cohort in ("all", "no_observed_own_trade"):
                cohort_rows = (
                    group
                    if cohort == "all"
                    else [
                        row
                        for row in group
                        if row["own_trade_status"] == "absent_in_covered_window"
                    ]
                )
                censoring = {}
                for relative_bin in ("unknown", "0-10", "10-30", ">30"):
                    selected_bin = [
                        row
                        for row in cohort_rows
                        if row["relative_bin"] == relative_bin
                    ]
                    excluded = sum(row["status"] != "complete" for row in selected_bin)
                    censoring[relative_bin] = dict(
                        total=len(selected_bin),
                        excluded=excluded,
                        rate=excluded / len(selected_bin) if selected_bin else None,
                    )
                reports.append(
                    dict(
                        size_near=size,
                        cap_minutes=cap,
                        side=side,
                        subset=subset,
                        cohort=cohort,
                        censoring_by_absolute_relative_bps=censoring,
                        censoring_by_sign_source=censoring_breakdown(cohort_rows),
                        own_trade_counts=dict(
                            Counter(row["own_trade_status"] for row in cohort_rows)
                        ),
                        drift_adjusted_summary=summarize(
                            cohort_rows, "drift_adjusted_bps"
                        ),
                        **summarize(cohort_rows),
                    )
                )
    return dict(
        schema_version=2,
        input_diagnostics=input_diagnostics or [],
        observation_counts=counts,
        valid_observations=len(samples),
        window_minutes=window_minutes,
        max_pool_age_seconds=max_pool_age,
        max_gap_seconds=max_gap,
        own_lookback_minutes=own_lookback_minutes,
        experiment_start=experiment_start,
        experiment_end=experiment_end,
        excluded_boundary_windows=boundary_windows,
        own_trade_coverage=dict(
            receipt_guard_present=bool(own_trades and "completeness_from_ms" in own_trades),
            uncertain_enrichment_count=own_trades.get("uncertain_enrichment_count")
            if own_trades
            else None,
            isolated_count=own_trades.get("isolated_count") if own_trades else None,
            pending_enrichment_count=own_trades.get("pending_enrichment_count")
            if own_trades
            else None,
            absence_eligible=covered_from is not None,
        ),
        collection_diagnostics=collection_diagnostics,
        enable_alignment=enable_alignment(events),
        censoring_diagnostics=[
            {
                key: report[key]
                for key in (
                    "size_near",
                    "cap_minutes",
                    "side",
                    "subset",
                    "cohort",
                    "status_counts",
                    "censoring_by_sign_source",
                )
            }
            for report in reports
        ],
        disabled_intervals=[
            dict(
                start_epoch_seconds=start,
                end_epoch_seconds=end if math.isfinite(end) else None,
                open_ended=not math.isfinite(end),
            )
            for start, end in disabled
        ],
        excluded_disabled_windows=disabled_windows,
        diagnostics={
            field: dict(
                median=statistics.median(sample[field] for sample in samples),
                maximum=max(sample[field] for sample in samples),
            )
            if samples
            else None
            for field in ("pool_age_seconds", "btc_spread_bps", "near_spread_bps")
        },
        reports=reports,
        orders=rows,
        limitations=[
            "Hourly synthetic orders; no match to actual orders, expiry, fills or portfolio opportunity cost",
            "Same >=150 minute eligibility window for every cap; censor counts are retained",
            "Overlapping orders are not independent; uncertainty uses circular three-calendar-day blocks, minimum 14 observed days",
            "Integer output plus fractional diagnostic; size sweeps do not prove available capacity",
            "Observed reserves include all real trades; hypothetical orders do not change the reserve path",
            "Own-trade exclusion covers only supplied complete intervals; earlier trades can still affect reserves and baseline",
            "Drift diagnostic uses log output ratios, with buy sign -1 and sell sign +1; it is not realized alpha",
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
    parser.add_argument("--max-gap", type=float, default=180)
    parser.add_argument("--own-lookback-minutes", type=float, default=120)
    parser.add_argument("--experiment-start", type=float, help="UTC epoch seconds")
    parser.add_argument("--experiment-end", type=float, help="UTC epoch seconds")
    parser.add_argument(
        "--own-trades", help="JSON export with sender, coverage and pool-tagged trades"
    )
    args = parser.parse_args()
    events, input_diagnostics = [], []
    for path in args.logs:
        accepted, diagnostic, digest = read_archive_file(path)
        events.extend(accepted)
        input_diagnostics.append(
            dict(source_index=len(input_diagnostics), sha256=digest, **diagnostic)
        )
    sizes = tuple(Decimal(size) for size in args.sizes.split(","))
    own_trades = None
    if args.own_trades:
        with open(args.own_trades, encoding="utf-8") as handle:
            own_trades = json.load(handle)
    print(
        json.dumps(
            analyze(
                events,
                sizes=sizes,
                window_minutes=args.window_minutes,
                max_pool_age=args.max_pool_age,
                max_gap=args.max_gap,
                own_trades=own_trades,
                own_lookback_minutes=args.own_lookback_minutes,
                experiment_start=args.experiment_start,
                experiment_end=args.experiment_end,
                input_diagnostics=input_diagnostics,
            ),
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
