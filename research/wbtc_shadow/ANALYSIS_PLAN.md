# WBTC analysis definitions

Prepared 2026-12-01 without reading production comparison outcomes. Only the
diagnostic projection in the README (counts, ages, spreads and collection
state) was inspected while this was written and reviewed.

**Freeze.** These definitions are frozen when the pull request that adds this
file is merged into `develop`. The merge commit and date are recorded in
[issue #13](https://github.com/fathens/zaciraci/issues/13) and in the operational
record; `compare_lookbacks.py` also hashes this file into its output. After the
freeze, changing a definition here requires a new dated section that states the
reason and whether any comparison outcome had been seen, never a silent edit.
Freezing the definitions does not complete the verification steps below: run the
comparison only after the acceptance checklist is satisfied, and continue
collection and diagnostic-only inspection until then. No live configuration
changes are required.

## Scope and fixed inputs

Apply to the four-week collection whose recorded healthy start is 2026-12-01
03:50 UTC. Confirm that timestamp against the operational record before analysis;
do not infer the experiment boundaries from the first/last surviving log line.
Keep the experiment bounds, input file hashes, own-trade export hash, analyzer
commit and this plan's commit in the analysis record.

Use schema 2 only. Keep sizes 1/5/10/20 NEAR equivalent, buy/sell separate,
caps 0/30/60/120 minutes, 150-minute observation windows, 15-minute execution
latency, 10bps trigger and 30-second maximum pool age. Keep all-hours and
near-00UTC results separate. Do not pick a winning size, side, cap, subset or
lookback after seeing outcomes. Cap 0 is a control, not a positive-gain candidate.

Pre-start observations may supply causal baseline history and own-trade lookback,
but are not experiment orders. Include only hourly targets at or after the
recorded healthy start for which `target + 120 + 150 * 60 + 120` seconds (start
tolerance, window, endpoint tolerance) is no later than the recorded stop. The
test uses the scheduled target, never the arrival time of the first sample, so
the population does not depend on what was observed. Keep excluded boundary
counts separately. Do not silently expand the experiment to make a window
complete.

## Decision 1: keep observed-time gap eligibility

For this collection, retain the existing `--max-gap 180` rule; do not replace it
with scheduled-tick eligibility during the experiment. In a candidate's common
observation window, any adjacent retained observations more than 180 seconds
apart cause `market_gap`. Exactly 180 seconds remains allowed. No interpolation
or fabricated observation is permitted. Every cap uses the same eligibility.

This is explicitly a time-gap rule, not an allowed total missing-tick count:

- There is no separate per-window cap on the total number of missing ticks.
- With exactly 60-second sampling and no jitter, two consecutive missing ticks
  can leave a 180-second gap and pass. Three leave a 240-second gap and fail.
- Request/response jitter changes that mapping. A missed-tick count cannot be
  inferred reliably by dividing observed time gaps by 60.
- Start and endpoint tolerance remain 120 seconds; they are not interpolation.
- Existing baseline, unavailable/invalid observation, disabled-interval and
  execution-completeness checks continue to apply independently.

Rationale: this preserves the implemented eligibility across old and new schema-2
observations, avoids a mid-experiment selection change, and states exactly what
missingness is tolerated. It does not imply that missing data are random or that
release decisions during a gap are known.

Legacy schema-2 logs lacking scheduling metadata retain the existing observed-time
fallback. Count missing metadata separately; do not invent scheduled times.
Schema-1 and unknown versions must not be mixed into the cohort. Their drop counts
and any coverage discontinuities must be visible before interpreting results.

No eligibility migration is planned for this four-week experiment. A future
scheduled-tick implementation must first compare inclusion/exclusion identities
and reasons on identical input files, without inspecting returns to select the
rule. It needs a separately frozen protocol and must not silently replace this
experiment's primary analysis. Current CLI overrides remain exploratory and must
not be presented as this protocol's primary result.

## Decision 2: compare lookbacks on common coverage

Run all four lookbacks: 120, 240, 480 and 1440 minutes. Longer lookbacks only
change own-trade classification, not quotes or market eligibility. Use the same
event files, market settings and verified own-trade export for every run.

For each size, side, cap and UTC subset:

1. Match order identities by scheduled UTC target, size, side and cap. Reject
   duplicates or incompatible inputs rather than aligning rows by position.
2. Restrict the sensitivity population to targets with independently verified
   own-trade coverage from 1440 minutes before the actual window start through
   the full observation window plus 120-second endpoint tolerance. A short
   lookback must not gain samples merely because its export starts later.
3. On that common population, retain all eligibility/exclusion counts. For mean
   outcomes, use only complete rows; distinguish unknown coverage, known trades,
   incomplete market windows and other exclusion reasons.
4. Let C120, C240, C480 and C1440 be complete rows with no observed pool-974
   self-trade in their respective covered intervals. Verify nesting:
   C1440 is a subset of C480, C480 of C240, and C240 of C120. Failure means a
   data/implementation mismatch; withhold interpretation until resolved.
5. Report the common cohort C1440 and disjoint difference cohorts
   C120 minus C240, C240 minus C480, and C480 minus C1440. Also report each
   C_L minus C1440 for direct comparison with the longest lookback.
6. Verify identical per-order outcomes on every common intersection. A changed
   lookback cannot change the outcome of an identical order under this protocol.

For each non-control cap, report the mean of C_L, the mean of C1440 and the
difference `mean(C_L) - mean(C1440)` for L=120/240/480. Report difference-cohort
counts, daily coverage, means and exclusions as context, not as independent
randomized treatment groups. `all` remains descriptive and is not evidence that
the no-observed-self-trade cohort is uncontaminated.

## Decision 3: archive inputs and recovered events

The analysis input is every `*.jsonl` file in the archive directory, including
`*.backfill.jsonl`. The live capture can miss events without a disconnect; a
reconcile job copies events that are missing from the archive out of Fly's own
retained log store (about a week, measured) through the same decoder and stores
them in the separate backfill files. They are the collector's own events from the
same authenticated source, so they are analysed as ordinary observations:

- Identical duplicates collapse to one observation; `duplicate_observation` and
  `conflicting_timestamps` remain visible. A conflict is never resolved by
  preferring one file.
- Gap eligibility (Decision 1) is evaluated on the merged input. A minute that
  was recovered is not a gap; a minute absent from both sources is.
- `archive_disconnected` is a capture-side marker. It neither creates nor
  excuses a collection gap and is not a disabled interval.
- Recovered events are not fabricated or interpolated. Nothing is recovered from
  any source other than Fly's log store for this app.
- Record every recovery, outage, restart and setting change in the operational
  record, and keep the backfill files and recovery log with the archive.

Archive checks. A record is accepted only with schema version 2, a valid
envelope, an event name from the collector's fixed set (or the capture's
`archive_disconnected`) and the time its type needs. Anything else is dropped and
counted by reason with its line range, never silently skipped; the comparison
refuses an input with dropped records. Records are split on the newline
character only. `enable_alignment` checks the collector contract that an enable
transition carries the same `requested_at_ms` as that tick's observation: the
collector emits `collection_enabled` only at the start of a tick, so the one
legitimate enable without a matching observation is a tick that ended disabled.
Any other enable is unexplained, meaning a broken contract or lost records, and
withholds inference. Each `archive_disconnected` marker carries the number of log
entries the capture could not decode before that disconnect; those entries never
reached the archive. The totals are reported (`capture_decode_errors`) and, while
nonzero, withhold inference until the archive attestation is given.

Attest archive boundaries (`--archive-verified`) only when the operational
record shows the healthy start and the recorded stop, every outage longer than
Fly's retention is listed, the final reconcile over the last days of the
experiment recovered nothing further, the input diagnostics report no dropped
records, and every disconnect that reports decode errors or an unknown count was
followed by a reconcile against Fly's log store while those entries were still
retained. A state transition lost at capture and never recovered would remove a
disabled interval, which gap eligibility cannot detect. The bounds for this collection are start 1796097000
(2026-12-01 03:50:00 UTC) and the stop time actually recorded when collection is
disabled; 1798516200 (2026-12-29 03:50:00 UTC) is the plan, not a substitute for
the recorded value.

## Own-trade evidence

Absence of own trades is claimed only from a ref_flow export whose completeness
counts are zero, which carries the receipt guard (`completeness_from_ms`, at
least 10 minutes before the requested start) and which covers 1440 minutes before
the first window. An export without the guard still establishes the trades it
lists, but every other window is unknown, in the analyzer as well as in the
comparison. The guard is a finite margin: it reduces, and cannot bound, the
risk from arbitrarily delayed receipts.

Before attesting upstream completeness (`--own-trades-verified`), run
`reconcile_own_trades.sql` over the same interval. It matches the bot's own
recorded transactions (`trade_transactions`) to ref_flow by transaction hash,
requires an ingested trade whose input and output tokens equal the swap the bot
recorded, and must report `reconciled: true`. That token check is the part that
is independent of ingestion; the frame's `trade_count` is written together with
the rows and only reveals a damaged table. Its interval is in recording time, so widen it by a
few minutes on both sides. The check is one-directional: it detects recorded
trades that ingestion missed, not trades missing from both sources, and zero
recorded trades is consistent with either no trading or no recording. State which
of those the operational record supports. Any unreconciled transaction withholds
the affected comparison until it is explained.

## Dependence-aware uncertainty and withholding rules

Do not compare independent confidence intervals or use CI overlap as a test.
For a difference of cohort means, resample the same circular three-calendar-day
blocks for both cohorts, using one common calendar and the same draw indices.
Retain zero-observation dates. Recompute both means and their difference within
each draw; do not subtract bounds from separately bootstrapped reports.

Use 2,000 draws, seed 20261128 and percentile endpoints matching the existing
analyzer. A contrast `mean(C_L) - mean(C1440)` gets an interval only when all
three of these hold; otherwise it is withheld with the reason named:

- C_L and C1440 each have rows on at least 14 UTC days
  (`insufficient_observed_days`).
- The difference cohort `C_L minus C1440` has rows on at least 14 UTC days
  (`insufficient_difference_days`). Because C1440 is a subset of C_L, the whole
  difference of means comes from these rows:
  `(|D| / |C_L|) * (mean(D) - mean(C1440))`. Without this floor a handful of rows
  on three days can produce an interval that excludes zero.
- At least 1,900 of the 2,000 draws are valid (`insufficient_valid_draws`).

These thresholds are operational minimums, not proof of independence or adequate
statistical power. Keep counts and point estimates when a CI cannot be supplied,
but label inference withheld. When prerequisites are unverified the output keeps
what the data alone would have said in `underlying_status` and
`underlying_reason`, next to the final withheld status.

- Missing/unverified own-trade coverage, non-nested cohorts, mismatched common
  outcomes or unexplained archive boundaries: withhold the affected comparison.
- Nonzero collection diagnostics, dropped archive records or an unexplained
  enable transition (see Archive checks): withhold every contrast.
- Empty C1440: withhold lookback sensitivity inference; do not substitute 120.
- An empty difference cohort means no membership change for that contrast, not
  proof that earlier trades have no reserve impact. Record structural equality
  instead of manufacturing a CI for an empty cohort.
- A contrast CI excluding zero is exploratory evidence of sensitivity to sample
  selection. A CI including zero is inconclusive, not equivalence or robustness.
- Opposite signs among nonempty C_L mean estimates prevent a claim that the
  observed improvement is directionally stable across lookbacks. Zero or missing
  estimates do not count as supporting a positive claim.
- No practical-equivalence margin is defined. Consequently no result may be
  labeled statistically equivalent across lookbacks. Do not choose a margin
  after seeing outcomes.
- The many sizes, caps, directions and subsets are exploratory, not multiplicity-
  adjusted confirmatory tests. Even uniformly positive results do not authorize
  live adoption; freeze a candidate and use a new holdout for generalization.

Even 1440 minutes is not a validated washout period. Time alone does not undo
constant-product reserve impact. This protocol cannot identify counterfactual
reserves or causal profit, and the drift diagnostic does not change that limit.

## Self-review and acceptance

The design avoids three misleading comparisons: a short lookback gaining data
through shorter coverage requirements; separate bootstrap draws treating shared
observations as independent; and a nonsignificant difference being called robust.
Retaining the observed-time rule also avoids claiming that 180 seconds means
exactly one permitted missing tick.

- [x] Review these definitions and freeze them before outcome access (see Freeze).
- [x] Implement explicit experiment bounds and longest-lookback common coverage.
- [x] Implement keyed cohort membership checks and difference-cohort output.
- [x] Implement shared-calendar block resampling for contrasts, with tests for
      identical cohorts, overlapping cohorts, sparse days and empty differences.
- [x] Add fixture-based tests for nesting, unchanged common outcomes, unknown
      coverage and all withholding conditions; use synthetic data, not live returns.
- [x] Schema/envelope drop and missing-time diagnostics, required before any
      event version change.
- [x] Receipt-delay guard in the export and a reconciliation query between
      recorded trades and ref_flow.

Still required at analysis time, per run, before any attestation flag is used:

- [ ] Verify archive boundaries against the operational record (Decision 3).
- [ ] Export own trades over the full interval with zero completeness counts and
      run the reconciliation query; record both outputs' hashes.
- [ ] Inspect `collection_diagnostics`, `input_diagnostics` and `enable_alignment`.

Known limit: the `requested_at_ms` contract is verified on archived data by
`enable_alignment`, not by a collector-level test of the polling loop. It can
only judge enables that reached the archive.

Known limit: a capture process that dies without writing its
`archive_disconnected` marker leaves no decode-error count. Such a loss is
visible only as a gap in observations or through the reconcile against Fly's log
store, which is why that reconcile is part of the archive attestation.

Known limit: the reconciliation's token check passes when at least one ingested
trade has the recorded input and output tokens. If one transaction split the same
swap over several receipts and one was lost, it would not be detected.

The attestation flags are recorded in the comparison output as
`operator_attested` or `not_attested`; they are an operator's statement, not a
check performed by the tool.

`compare_lookbacks.py` runs the four analyses on the same input and implements
common-coverage cohorts and joint contrasts. It records input and source hashes.
Archive-boundary and upstream own-trade completeness attestations default to false;
without them it reports descriptive counts/estimates but withholds inference.
An attestation is an operator assertion backed by independent evidence, not proof
created by a flag. A report may still withhold inference after both attestations,
for example when collection diagnostics are nonzero or the reference is empty.

The existing shell loop in README produces four standalone reports only and
does not implement the joint comparisons. Neither command performs the per-run
verification above.
