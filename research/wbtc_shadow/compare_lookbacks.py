"""Exploratory common-coverage lookback contrasts; never submits transactions."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import sys

from analyze_wbtc_shadow import (
    BOOTSTRAP_BLOCK_DAYS,
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    LONGEST_LOOKBACK_MINUTES,
    MIN_OBSERVED_DAYS,
    MIN_VALID_DRAWS,
    analyze,
    is_number,
    percentile_interval,
    read_archive_file,
)

LOOKBACKS = (120, 240, 480, LONGEST_LOOKBACK_MINUTES)
PRIMARY_SIZES = tuple(Decimal(value) for value in (1, 5, 10, 20))


def identity(row):
    return row["time"], row["size_near"], row["side"], row["cap_minutes"]


def cohort_summary(rows):
    values = [row["improvement_bps"] for row in rows]
    return dict(
        count=len(rows),
        observed_days=len({int(row["time"] // 86400) for row in rows}),
        mean_bps=statistics.mean(values) if values else None,
    )


def joint_contrast(short, reference, first_day, last_day):
    short_index = {identity(row): row for row in short}
    reference_index = {identity(row): row for row in reference}
    if len(short_index) != len(short) or len(reference_index) != len(reference):
        raise ValueError("Duplicate order identity")
    if not reference_index.keys() <= short_index.keys():
        raise ValueError("Non-nested contrast cohorts")
    if any(short_index[key] != row for key, row in reference_index.items()):
        raise ValueError("Mismatched common order")
    if first_day > last_day or any(
        not first_day <= row["time"] // 86400 <= last_day
        or not math.isfinite(row["improvement_bps"])
        for row in short
    ):
        raise ValueError("Invalid contrast calendar or outcome")
    summary, anchor = cohort_summary(short), cohort_summary(reference)
    result = dict(
        short=summary,
        reference=anchor,
        difference_bps=(summary["mean_bps"] - anchor["mean_bps"])
        if short and reference else None,
        ci95_bps=None,
        valid_draws=0,
        status="withheld",
        reason=None,
        calendar_days=last_day - first_day + 1,
    )
    if not reference:
        result["reason"] = "empty_reference"
        return result
    if short_index.keys() == reference_index.keys():
        result.update(status="structural_equality", reason="no_membership_change")
        return result
    if min(summary["observed_days"], anchor["observed_days"]) < MIN_OBSERVED_DAYS:
        result["reason"] = "insufficient_observed_days"
        return result
    # The whole difference of means comes from the rows only the shorter lookback
    # keeps, so that cohort needs the same minimum spread of days.
    difference_days = {
        int(row["time"] // 86400)
        for key, row in short_index.items()
        if key not in reference_index
    }
    result["difference_observed_days"] = len(difference_days)
    if len(difference_days) < MIN_OBSERVED_DAYS:
        result["reason"] = "insufficient_difference_days"
        return result
    daily = []
    for rows in (short, reference):
        buckets = defaultdict(list)
        for row in rows:
            buckets[int(row["time"] // 86400)].append(row["improvement_bps"])
        daily.append([
            (sum(buckets[day]), len(buckets[day]))
            for day in range(first_day, last_day + 1)
        ])
    rng = random.Random(BOOTSTRAP_SEED)
    draws = []
    days = last_day - first_day + 1
    for _ in range(BOOTSTRAP_DRAWS):
        selected = []
        while len(selected) < days:
            start = rng.randrange(days)
            selected.extend((start + offset) % days for offset in range(BOOTSTRAP_BLOCK_DAYS))
        selected = selected[:days]
        means = []
        for calendar in daily:
            count = sum(calendar[day][1] for day in selected)
            if not count:
                break
            means.append(sum(calendar[day][0] for day in selected) / count)
        if len(means) == 2:
            draws.append(means[0] - means[1])
    result["valid_draws"] = len(draws)
    if len(draws) < MIN_VALID_DRAWS:
        result["reason"] = "insufficient_valid_draws"
        return result
    draws.sort()
    interval = percentile_interval(draws)
    result.update(
        ci95_bps=interval,
        status="exploratory_sensitivity" if interval[0] > 0 or interval[1] < 0
        else "inconclusive",
    )
    return result


def compare_reports(reports, archive_verified=False, own_trades_verified=False):
    if set(reports) != set(LOOKBACKS):
        raise ValueError("Require exactly 120/240/480/1440 minute reports")
    base = reports[120]
    if (base["schema_version"], base["window_minutes"],
        base["max_pool_age_seconds"], base["max_gap_seconds"]) != (2, 150, 30, 180):
        raise ValueError("Settings do not match the frozen primary protocol")
    start, end = base["experiment_start"], base["experiment_end"]
    if not is_number(start) or not is_number(end) or start >= end:
        raise ValueError("Require explicit finite experiment bounds")
    settings = (
        "schema_version", "window_minutes", "max_pool_age_seconds", "max_gap_seconds",
        "experiment_start", "experiment_end", "own_trade_coverage",
        "observation_counts", "collection_diagnostics", "disabled_intervals",
        "excluded_disabled_windows", "excluded_boundary_windows",
        "input_diagnostics", "enable_alignment",
    )
    indexes = {}
    for lookback in LOOKBACKS:
        report = reports[lookback]
        if report["own_lookback_minutes"] != lookback or any(
            report[key] != base[key] for key in settings
        ):
            raise ValueError("Incompatible analysis reports")
        index = {}
        for row in report["orders"]:
            if type(row["longest_lookback_covered"]) is not bool or row["own_trade_status"] not in (
                "present", "unknown", "absent_in_covered_window",
            ):
                raise ValueError("Invalid own-trade classification")
            key = identity(row)
            if key in index:
                raise ValueError("Duplicate order identity")
            if not start <= row["time"] <= row["window_start"] <= row["window_end"] <= end:
                raise ValueError("Order outside experiment bounds")
            index[key] = row
        indexes[lookback] = index
    for lookback in LOOKBACKS[1:]:
        if indexes[lookback].keys() != indexes[120].keys():
            raise ValueError("Mismatched order population")
        for key, row in indexes[120].items():
            other = indexes[lookback][key]
            if {name: value for name, value in row.items() if name != "own_trade_status"} != {
                name: value for name, value in other.items() if name != "own_trade_status"
            }:
                raise ValueError("Lookback changed common order outcome or eligibility")
    reasons = []
    if not archive_verified:
        reasons.append("archive_boundaries_unverified")
    if not own_trades_verified:
        reasons.append("upstream_own_trade_completeness_unverified")
    if not base["own_trade_coverage"]["absence_eligible"]:
        reasons.append("own_trade_coverage_unknown")
    if not base["own_trade_coverage"].get("receipt_guard_present", False):
        reasons.append("receipt_completeness_guard_missing")
    if any(base["collection_diagnostics"].values()):
        reasons.append("collection_diagnostics_require_review")
    if base["enable_alignment"]["unexplained"]:
        reasons.append("enable_alignment_requires_review")
    # Entries the capture could not decode never reached the archive. They are
    # cleared only by the archive attestation, which covers reviewing them.
    capture_losses = sum(
        item["counts"].get("capture_decode_errors", 0)
        + item["counts"].get("capture_decode_errors_unknown", 0)
        for item in base["input_diagnostics"]
    )
    if capture_losses and not archive_verified:
        reasons.append("capture_decode_errors_unreviewed")
    # The CLI refuses dropped records outright; this keeps library callers safe too.
    if any(item["counts"].get("dropped_records", 0) for item in base["input_diagnostics"]):
        reasons.append("archive_records_dropped")
    groups = defaultdict(set)
    for key, row in indexes[120].items():
        group = row["size_near"], row["side"], row["cap_minutes"]
        groups[(*group, "all_hours")].add(key)
        near = groups.setdefault((*group, "near_00utc"), set())
        if int(row["time"] // 3600) % 24 in (23, 0, 1):
            near.add(key)
    output = []
    for (size, side, cap, subset), population in sorted(groups.items()):
        common = {key for key in population if indexes[120][key]["longest_lookback_covered"]}
        cohorts = {}
        exclusions = {}
        for lookback in LOOKBACKS:
            cohorts[lookback] = {
                key for key in common
                if indexes[lookback][key]["own_trade_status"] == "absent_in_covered_window"
                and indexes[lookback][key]["status"] == "complete"
            }
            exclusions[str(lookback)] = dict(
                market_status_counts=dict(Counter(indexes[lookback][key]["status"] for key in common)),
                own_trade_counts=dict(Counter(indexes[lookback][key]["own_trade_status"] for key in common)),
            )
        for shorter, longer in zip(LOOKBACKS, LOOKBACKS[1:]):
            if not cohorts[longer] <= cohorts[shorter]:
                raise ValueError("Non-nested lookback cohorts")

        def rows(keys):
            return [indexes[120][key] for key in sorted(keys)]

        summaries = {str(lookback): cohort_summary(rows(cohorts[lookback])) for lookback in LOOKBACKS}
        contrasts = {}
        for lookback in LOOKBACKS[:-1]:
            contrast = joint_contrast(
                rows(cohorts[lookback]), rows(cohorts[1440]),
                math.floor(start / 86400), math.ceil(end / 86400) - 1,
            )
            # Keep what the data alone would have said next to the final status.
            contrast.update(underlying_status=contrast["status"],
                            underlying_reason=contrast["reason"])
            if reasons:
                contrast.update(status="withheld", reason="prerequisites_unverified", ci95_bps=None)
            elif cap == 0:
                contrast.update(status="control", reason="zero_cap_control", ci95_bps=None)
            contrasts[str(lookback)] = contrast
        means = [summary["mean_bps"] for summary in summaries.values()]
        output.append(dict(
            size_near=size, side=side, cap_minutes=cap, subset=subset,
            population=len(population), common_coverage_count=len(common),
            excluded_common_coverage=len(population - common),
            exclusions=exclusions, cohorts=summaries,
            adjacent_differences={
                f"{shorter}_minus_{longer}": cohort_summary(rows(cohorts[shorter] - cohorts[longer]))
                for shorter, longer in zip(LOOKBACKS, LOOKBACKS[1:])
            },
            reference_differences={
                str(lookback): cohort_summary(rows(cohorts[lookback] - cohorts[1440]))
                for lookback in LOOKBACKS[:-1]
            },
            contrasts=contrasts,
            opposite_mean_signs=any(value is not None and value > 0 for value in means)
            and any(value is not None and value < 0 for value in means),
        ))
    return dict(
        protocol="observed_gap_common_coverage_v1",
        experiment_start=start, experiment_end=end,
        attestations=dict(
            archive_boundaries="operator_attested" if archive_verified else "not_attested",
            upstream_own_trade_completeness="operator_attested"
            if own_trades_verified else "not_attested",
        ),
        capture_decode_errors=capture_losses,
        withholding_reasons=reasons, groups=output,
        limitations=[
            "Exploratory contrasts, not equivalence tests or live-adoption approval",
            "Coverage attestations require independent upstream and archive verification",
            "1440 minutes is not a validated washout period",
            "Three-day blocks and minimum day counts do not guarantee independence",
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+")
    parser.add_argument("--own-trades", required=True)
    parser.add_argument("--experiment-start", required=True, type=float, help="UTC epoch seconds")
    parser.add_argument("--experiment-end", required=True, type=float, help="UTC epoch seconds")
    parser.add_argument("--archive-verified", action="store_true")
    parser.add_argument("--own-trades-verified", action="store_true")
    args = parser.parse_args()
    events, sources, diagnostics = [], [], []
    for name in args.logs:
        accepted, diagnostic, digest = read_archive_file(name)
        if any(source["sha256"] == digest for source in sources):
            raise ValueError("Duplicate archive input")
        if diagnostic["counts"].get("dropped_records", 0):
            raise ValueError("Unsupported archive record; inspect input diagnostics first")
        sources.append(dict(path=name, sha256=digest))
        events.extend(accepted)
        diagnostics.append(dict(source_index=len(diagnostics), sha256=digest, **diagnostic))
    data = Path(args.own_trades).read_bytes()
    own_trades = json.loads(data)
    reports = {
        lookback: analyze(
            events, sizes=PRIMARY_SIZES,
            own_trades=own_trades, own_lookback_minutes=lookback,
            experiment_start=args.experiment_start, experiment_end=args.experiment_end,
            input_diagnostics=diagnostics,
        )
        for lookback in LOOKBACKS
    }
    result = compare_reports(reports, args.archive_verified, args.own_trades_verified)
    result["inputs"] = dict(logs=sources, own_trades_sha256=hashlib.sha256(data).hexdigest())
    result["code_sha256"] = {
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("analyze_wbtc_shadow.py", "compare_lookbacks.py", "ANALYSIS_PLAN.md")
    }
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit(f"error: {error}")
