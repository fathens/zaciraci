# WBTC market timing experiment (schema 2)

## Enable, stop and retire

Default settings:

| Key | Default | Meaning |
|---|---|---|
| `WBTC_SHADOW_ENABLED` | `false` | Per-tick collection gate, through ConfigResolver |
| `WBTC_SHADOW_RPC_URL` | empty | Startup-only secret environment variable; dedicated HTTPS RPC |

Set the URL through the deployment's secret environment mechanism before process
startup. Only the enable flag uses runtime config. Changing the URL requires a
restart; turning collection off does not. The URL is not a ConfigResolver key and
does not appear in resolved key definitions. If an older version stored a URL in
config_store, remove that legacy entry and its credential-bearing history through
the approved operational procedure, and rotate any exposed provider key.

Before enabling, run this check as a read-only user and require zero rows; it
reports only key names/counts, never secret values:

```sql
SELECT 'config_store' AS source, key, count(*)
FROM config_store WHERE key = 'WBTC_SHADOW_RPC_URL' GROUP BY key
UNION ALL
SELECT 'config_store_history', key, count(*)
FROM config_store_history WHERE key = 'WBTC_SHADOW_RPC_URL' GROUP BY key;
```
No endpoints, credentials, Fly deployments or production settings are changed by
this patch. There are no wallet, signing, execution or simulation dependencies in
the collector. Binance's public endpoint remains the reference-price source.

Before enablement, start the archive helper on durable storage with authenticated
Fly CLI. Enable JSON info logs. Keep the existing single Fly instance.

```sh
python research/wbtc_shadow/capture_wbtc_logs.py --app zaciraci --directory /durable/path/wbtc-shadow
```

The helper depends on the `fly logs --json` output format. Current flyctl prints
each log entry over several lines, with only the entry's own braces in column
zero; the helper reassembles those lines into one document and still accepts one
compact document per line. If flyctl changes this layout, every entry fails to
decode and nothing is archived, so confirm that events reach the files after
installing or upgrading flyctl. A reconnect does not replay Fly's backlog.

Verify minute `market` events and inspect `market_rejected`,
`market_unavailable` and `worker_failed`.
Check the first tick's `collection_enabled` or `collection_disabled` event too.
Before analysis, inspect every `collection_diagnostics` count. Expected clean
collection has all counts zero; investigate nonzero counts rather than silently
treating missing logs as planned downtime.
Before freezing the analysis definitions, use only this diagnostic projection
(requires `jq`), never the full JSON. Do not insert `tee` or save unfiltered
output: `reports` and `orders` contain comparison outcomes.

```bash
set -o pipefail
python research/wbtc_shadow/analyze_wbtc_shadow.py /durable/path/wbtc-shadow/*.jsonl \
  | jq '{collection_diagnostics, observation_counts, diagnostics, own_trade_coverage, valid_observations, excluded_disabled_windows, disabled_intervals, censoring_diagnostics, input_diagnostics, enable_alignment}'
```

`censoring_diagnostics` contains counts only, separated by size,
cap, side, UTC subset and own-trade cohort. Each bin retains the sign of the
baseline-relative pool/CEX deviation (not multiplied by order direction), absolute magnitude,
initial/proxy/unknown source and exclusion status. Empty cohorts have empty bins,
not zero measured censoring. `disabled_intervals` lists inferred disabled ranges
in UTC epoch seconds; a null end means an open tail, not a known stop time. These
additive diagnostics do not change eligibility, quotes or comparison definitions.
`input_diagnostics` reports, per input file, accepted and dropped records, drop
reasons (schema mismatch, invalid envelope, decode error, missing evidence time)
and the line ranges of dropped runs, without copying any payload. Records with
an event name outside the collector's fixed set are dropped as `unknown_event`.
`capture_decode_errors` sums the entries the capture could not decode before each
disconnect; they never reached the archive, so confirm a reconcile against Fly's
log store covered them.
`enable_alignment` checks that each enable transition shares its time with an
observation request in the same session. The collector enables only at the start
of a tick, so the one legitimate exception is a tick that ended disabled
(`disabled_within_same_tick`); `unexplained` must be zero.

If a verified own-trade export is available, add `--own-trades own-trades.json`
before the pipe. Without it, own-trade coverage is unknown. The analyzer still
computes outcomes internally; this projection prevents displaying or archiving
them during quality inspection, rather than providing an access-control boundary.
The worker is mainnet-only. Testnet emits `worker_skipped` with `mainnet_only`
and starts no polling task, even when collection is enabled.
Schema 2 market and rejected observations are accepted by this analyzer. Schema 1 output
from the previous design is intentionally not mixed into the new experiment.

Plan four weeks from healthy collection, with the first week used to verify data
and accumulate history. The baseline uses at most 672 distinct 15-minute buckets
and requires 96; every observation is calculated causally using only samples known
at that time. Raw history can span process restarts if timestamps remain valid.
Retain exported logs for eight weeks. Disable the flag after four weeks unless an
extension is explicitly recorded. Review and remove or renew this research feature
by **2027-01-31**; the date is an operational deadline, not an automatic deletion.

### Retirement checklist

Disable collection, preserve the eight-week archive, and remove the worker call
and module from trade/lib.rs, the collector and tests, the enable key and its
key-count test update, the startup secret and fixture fields, and this research
directory, including fixtures and the SQL helper. The obsolete
`crates/trade/WBTC_SHADOW.md` stub has already been removed; do not recreate it.
Remove the Python CI step and unused trade reqwest/base64 dependencies
only after checking other callers. Remove the deployed secret separately.
Retirement is complete when `git grep -ni wbtc_shadow -- ':!Cargo.lock'` returns
zero matches. Also remove the research-only `postgresql-client` installation
(unless another caller needs it) and `WBTC_TEST_DATABASE_URL` from check.yml;
these names are not found by that grep.

## Analysis

Run full-output commands only after the definitions tracked in
[issue #13](https://github.com/fathens/zaciraci/issues/13) are frozen. Until then,
use the diagnostic-only projection in the runbook above.

```sh
python research/wbtc_shadow/analyze_wbtc_shadow.py /durable/path/wbtc-shadow/*.jsonl --sizes 1,5,10,20 --window-minutes 150 > comparison.json
```

An hourly schedule is independent of trades: first observation within 120 seconds
after the hour, equal hypothetical buy/sell weights, fixed inputs, 15-minute modeled
execution latency and a 10bps relative-deviation threshold. Compare immediate and
30/60/120-minute caps. `near_00utc` includes 23, 00 and 01 UTC, separately from all
hours, because the normal trading cron runs at 00 UTC. This remains a synthetic
subset, not an approximation to observed actual orders. Live polling is one minute;
historical 15-minute studies are not directly equivalent.

Reports include per-policy eligible/excluded counts, daily means, overall mean,
median, worst outcome, quantization diagnostics, SE and confidence intervals when
there are enough days. No data returns null/empty reports, never a fabricated gain.
Missing scheduled hours inside the recorded range remain counted. No statistic can
detect a wholly missing beginning/end of the experiment: verify archive coverage
against the separately recorded enable/disable dates.

Rejection reasons are `pool_configuration`, `empty_reserve`, `pool_age`,
`book_symbol`, `book_price`, `book_age`, and `observation_limit`.
The last omits raw data for size/safety limits; the others retain bounded raw data.

### Optional own-trade export

Keep persistence/ref_flow access outside the collector. Supply an externally
prepared, complete ref_flow export via `--own-trades own-trades.json`:

```json
{
  "sender": "bot.near",
  "pending_enrichment_count": 0,
  "uncertain_enrichment_count": 0,
  "isolated_count": 0,
  "covered_from_ms": 1795824000000,
  "covered_until_ms": 1795910400000,
  "completeness_from_ms": 1795823400000,
  "receipt_margin_ms": 600000,
  "trades": [
    {"sender": "bot.near", "timestamp_ms": 1795824060000, "pools": [974]}
  ]
}
```

Times are UTC epoch milliseconds of the actual trade; pools are all pool IDs
in its route. Export from ref_flow using sender, timestamp and hops/pools, not
from order-intent logs. Only assert a covered interval when receipt enrichment
and ingestion are complete, including confirmation of zero trades.
This tool requires zero pending, uncertain and isolated counts as well as declared
coverage; it cannot prove upstream ingestion completeness. Legacy exports missing any count
cannot establish absence, although known trades still establish presence.
If coverage is discontinuous, analyze each complete interval separately.
An unenriched transaction just before `from_ms` can have a later receipt inside
the requested interval and escape the completeness count, causing false absence
near the start. Export from several minutes before the earliest required lookback
boundary, and do not analyze windows needing coverage before that boundary.
This operational margin reduces the risk but cannot bound arbitrary receipt delays;
the export therefore counts incomplete enrichment from 10 minutes before the
requested start and writes `completeness_from_ms` and `receipt_margin_ms`. The
analyzer validates the guard when present and treats an export without it as
unable to establish absence: listed trades still count as present, every other
window is unknown. Exports made before the guard existed must be regenerated.

Without this input, own-trade status is unknown, not absent. Reports show both
all windows and a cohort with no observed pool-974 self-trade in fully covered
windows. Every cap uses the same full observation window plus endpoint tolerance
for exclusion, extended backward by `--own-lookback-minutes 120` (default).
Absence requires complete coverage of the lookback too. This prevents a 00:05 trade
from making the 01:00 near-UTC window appear unexposed. Trades before the lookback can still affect reserves and the rolling
baseline; this filtering does not construct counterfactual reserves. In particular,
the bot's 00 UTC executions may contaminate the near-00UTC subset.

**Freeze before outcome inspection:** two analysis definitions were open in
[issue #13](https://github.com/fathens/zaciraci/issues/13) and are now decided:

1. Lookback sensitivity is compared on a common-coverage population with nested
   cohorts and jointly resampled contrasts, with explicit withholding rules; CI
   overlap of separate reports is not used.
2. Gap eligibility keeps the observed-time rule with a 180-second limit for this
   collection. It is not an allowed missing-tick count, and no scheduled-tick
   migration happens during the experiment.

The [analysis definitions](ANALYSIS_PLAN.md) record the decisions, rationale,
applicable collection bounds and the verification still required per run. They
are frozen on merge of the pull request that adds them; the commit is recorded in
issue #13. The standalone report loop below does not implement the required
common-coverage cohort comparison or joint bootstrap contrasts;
`compare_lookbacks.py` does, with explicit experiment bounds.
Until that merge, and afterwards until the per-run verification in the
definitions is complete, restrict work to collection and data-quality checks, not
strategy conclusions.

After freezing these definitions and before interpreting results, run the required
lookback sensitivity analysis:

```sh
for minutes in 120 240 480 1440; do
  python research/wbtc_shadow/analyze_wbtc_shadow.py /durable/path/wbtc-shadow/*.jsonl \
    --own-trades own-trades.json --own-lookback-minutes "$minutes" > "comparison-$minutes.json"
done
```

For the joint comparison, use `compare_lookbacks.py` instead of comparing the
independent confidence intervals above. Run only after the definitions are frozen
and the per-run verification is complete. The two bounds below are
UTC epoch seconds from the verified operational record, not inferred log extrema:

```sh
python research/wbtc_shadow/compare_lookbacks.py /durable/path/wbtc-shadow/*.jsonl \
  --own-trades own-trades.json \
  --experiment-start "$EXPERIMENT_START_EPOCH" \
  --experiment-end "$EXPERIMENT_END_EPOCH" > lookback-comparison.json
```

Inference is withheld by default. Add `--archive-verified` and
`--own-trades-verified` only after independently checking archive boundaries and
upstream trade ingestion/enrichment completeness. These flags attest to evidence;
they do not perform those checks or repair missing data. Unknown archive schemas
fail closed rather than being silently dropped, as does the same file given
twice. The flags are recorded in the output as `operator_attested`. Counts and
point estimates remain exploratory even when a contrast interval can be reported.
Input files and source files are hashed in the output; record the reviewed commit
IDs separately.

Before attesting own-trade completeness, reconcile the bot's recorded
transactions with ref_flow over the same interval (read-only):

```sh
PGSERVICE=zaciraci_readonly psql -X -qAt -v ON_ERROR_STOP=1 \
  -v from_ms=1795824000000 -v until_ms=1795910400000 \
  -f research/wbtc_shadow/reconcile_own_trades.sql > own-trade-reconciliation.json
```

Require `reconciled: true`. A transaction is unreconciled when its id cannot be
parsed, ref_flow has no frame for it, the frame is not enriched, no trade row
exists, no trade row has the input and output tokens the bot recorded, the sender
differs, or the row count disagrees with the frame's `trade_count`. Only the
token check can catch a receipt the parser failed to return: ingestion writes
`trade_count` and the rows together. The interval is in the bot's recording time, not block time, so widen it
by a few minutes on both sides of the export interval; an inverted interval
reports `reconciled: false`. The output lists the accounts found in
`trade_transactions`, which is also how to confirm the `sender` used for the
export. It cannot detect trades missing from both sources.

Export coverage must include at least the longest lookback before the experiment.
Compare eligible counts, point estimates and confidence intervals at every setting,
including 1440 minutes; do not choose the best-performing cutoff. The default 120
minutes is not an empirically established washout period: constant-product reserve
impact does not decay merely with elapsed time. Even 1440 minutes cannot establish
uncontaminated reserves or a counterfactual baseline.

Reference extraction (read-only PostgreSQL credentials, verified UTC coverage):

```sh
PGSERVICE=zaciraci_readonly psql -X -qAt -v ON_ERROR_STOP=1 \
  -v sender=bot.near -v from_ms=1795824000000 -v until_ms=1795910400000 \
  -f research/wbtc_shadow/export_own_trades.sql > own-trades.json
```

Configure the read-only service in `.pg_service.conf` and credentials in a
permission-restricted `.pgpass`, not a connection URI in command-line arguments.
The SQL uses `ref_flow_trades.sender`, UTC `block_time`, and `pool_ids` in a
read-only repeatable-read snapshot with UTC session time. It counts all
`ref_flow_txs` in the requested interval with NULL `enriched_at`, including other
senders. `isolated_count` counts `attempts >= 3 AND trade_count = 0` (the current
`MAX_ENRICH_ATTEMPTS` threshold). Because isolation also sets `enriched_at`,
`uncertain_enrichment_count` conservatively counts `enriched_at IS NULL OR
(trade_count = 0 AND attempts > 0)`. Coverage is null unless this count is zero.
This may exclude successfully enriched zero-trade retries, deliberately preferring
unknown to false absence. Known trades are still exported.
NULL pool IDs are retained and rejected by the analyzer, not silently discarded.
Choose coverage including the lookback and final-window tolerance. Verify
collector pagination/coverage and enrichment completion independently first:
zero pending rows alone does not prove no trades occurred: transactions missing
from the DB cannot be counted. This query does not modify the DB.

Capture accepts only `shadow_market_event` wrappers; the analyzer also accepts
unwrapped archived events. Trust only this app's authenticated Fly logs and
controlled archive files: a wrapper is format validation, not authentication.

## Re-review decisions and collection contract

- The RPC host is normalized before comparison (including terminal dots);
  IP literals, near.org and trading-host aliases with the same normalized name
  are rejected. Malformed trading URLs fail closed. DNS/CNAME aliases and shared
  provider quotas still require operator verification.
- Rejected quality observations retain their raw fields with fixed reason codes.
  Strings are limited to 64 UTF-8 bytes, arrays to eight elements and raw payloads
  to 7 KiB, leaving envelope space below the 8 KiB event limit. Oversized data is
  omitted, never truncated into a plausible observation. Parsing, incomplete
  responses, block-hash mismatch and transport failures remain unavailable events:
  this is not a complete archive of arbitrary upstream HTTP responses.
- Events include scheduled tick time, request-start time and observation time.
  Schema 2 is extended additively; old observations without scheduling metadata
  fall back to observation time. Analysis revalidates raw rejected observations;
  acceptance is not determined by their collector label.
- Collection gaps are not random and retaining rejected observations does not
  recover outages. Reports include censor rates by absolute initial relative
  deviation; unavailable initial deviations are explicitly unknown. Scheduling
  metadata preserves leading/trailing failures in the attempted observation span,
  but cannot identify time before the first or after the last archived event.
- Reports are separated by side, size, cap and UTC subset. The original arithmetic
  improvement remains the primary quote-path metric. The drift diagnostic is
  `10000 * (ln(fractional_output_delayed/fractional_output_immediate) - sign * ln(fair_delayed/fair_immediate))`,
  with sign -1 for buy and +1 for sell. Both fair prices are measured at the
  modeled execution times. It uses fractional outputs to avoid satoshi quantization.
  Its median and bootstrap summary use the same daily-block method as raw improvement.
  This log-based diagnostic is not a causal alpha estimate.
- Use `--max-gap 180` (the default) to set the maximum observed-time gap between retained samples; scheduled
  start/end tolerance remains 120 seconds. Relaxing it does not interpolate missing
  quotes. The pool-age
  threshold is separately configurable via `--max-pool-age`. The 180-second
  limit is a time gap, not a count of missed ticks: with exact 60-second sampling
  two consecutive missed ticks still pass and three fail, and jitter shifts that
  mapping. It does not guarantee the release time inside an unobserved interval
  is known. The threshold is frozen for this collection in ANALYSIS_PLAN.md.
- Initial state and flag changes emit `collection_enabled` / `collection_disabled`
  with their observed effective time. Known disabled hours and windows crossing
  disabled intervals are excluded from censor rates and counted separately.
  Missing transition events cannot be reconstructed from silence. State is sampled
  before and after collection, not at the exact instant the config was written.
  `collection_diagnostics` reports `disabled_conflicts`,
  `sessions_missing_initial_state`, `disabled_session_resets`,
  `unterminated_disabled_intervals` and missing session IDs. An observed market,
  rejected observation or unavailable attempt closes a contradictory disabled
  interval; a new session's attempt also resets prior disabled inference.
  Recovery points bound the exclusion; they are not reconstructed enable times.
  Log loss before the first surviving event may be excluded as disabled, understating
  censoring. Inspect
  these counts before interpreting censor rates; an open disabled tail is explicit.
- Missing starts use a strictly earlier valid relative deviation at most 15 minutes
  old as a causal binning proxy. The source and age are reported; otherwise the bin
  is unknown. This proxy does not recover the contemporaneous missing deviation.
- Three-day bootstrap intervals are exploratory. Observed days / three is shown
  as a nominal block-count diagnostic, not an independence guarantee. Few blocks
  make confidence intervals unreliable.
- Binance availability depends on region; the configured Fly region is nrt.
  HTTP 451 or other errors must be treated as missing data, not zero improvement.

## Revision proposal and self-review

PR #9 review identified coupling to the live order path, unconditional polling,
shared RPC quota, selection bias and insufficient tests. The revised proposal is:

1. Remove all swap/strategy hooks, order IDs, queues and global generation state.
2. Collect only reserves, fee, block identity/time, raw BTC/NEAR bid/ask and HTTP
   request/receive times. Compute prices, baselines and hypothetical quotes offline.
3. Default off through `ConfigResolver`; require an explicit dedicated RPC endpoint.
4. Keep log storage as requested, with durable external capture and visible gaps.
5. Compare scheduled hourly hypothetical orders on a common 150-minute window,
   multiple sizes and daily-block uncertainty estimates.

Self-review findings and decisions:

- Synthetic orders avoid selection on actual WBTC fills, but do **not** remove
  real trades from observed reserves or model how a hypothetical order would change
  later market prices. Results are quote-path experiments, not realized alpha or
  an estimate of actual portfolio performance. No `confirmed`/expiry claims remain.
- Integer satoshi rounding still exists. Both integer and unrounded outputs are
  compared, with output-unit bps and maximum rounding discrepancy reported. Larger
  size sweeps do not establish executable capacity. Inputs are fixed at decision
  time for both immediate and delayed alternatives.
- To avoid selectively dropping long waits, every policy uses the same complete
  >=150-minute observation window. Gaps >180 seconds by default, incomplete windows and
  baseline warmup are counted, not assigned zero. This is conservative: outages can
  still bias the observed cohort, so report coverage before interpreting returns.
- Hourly orders overlap. Uncertainty uses 2,000 deterministic circular bootstrap
  draws with three-calendar-day blocks, preserving zero-observation calendar days.
  Fewer than 14 observed days yields no SE/CI. This does not guarantee independence
  or protect against repeated parameter selection. Freeze a candidate and obtain
  a new holdout before claiming generalization.
- Latest bookTicker replaces closed candles. Local request/receive times measure
  transport freshness, **not exchange event time**; quote skew/staleness can remain.
  Collector flags books older than five seconds and pool blocks older than 120
  seconds as rejected, preserving bounded raw observations. Analysis defaults to
  a stricter pool age of 30 seconds and reports the retained age/spread distribution.
- A separate host is required from configured trading RPCs, with no near.org
  fallback. Host separation cannot prove independent provider/IP quota. Before
  enabling, the operator must choose a separately budgeted endpoint and confirm
  that it does not compete with trading traffic. Requests have a 10-second timeout,
  40-second aggregate timeout, 64KiB body cap and no redirects. Errors omit URLs.
- OFF is re-read each minute (and after each request), so stopping collection does
  not require deployment. An already running request may take up to 40 seconds to
  finish. A lightweight supervisor remains asleep while disabled. Worker completion
  and panic are logged; a failed worker is not silently restarted.
- PostgreSQL would improve durability, but changing storage now would override the
  agreed log experiment. External capture is required; reconnect does not restore
  missing events. JSON arrays/malformed wrappers are rejected safely, and decode
  errors are counted per log entry and stream connection instead of producing a
  log per line. Truncated or oversized entries count as one error each.

## Validation

```sh
cargo test --manifest-path crates/common/Cargo.toml --lib config:: --offline
cargo test -p trade --lib wbtc_shadow::tests --offline
USE_MAINNET=false cargo test -p trade --lib wbtc_shadow::tests --offline
python -m unittest discover -s research/wbtc_shadow -p 'test_*.py'
```

The SQL integration test runs in CI against its isolated PostgreSQL service.
Locally set `WBTC_TEST_DATABASE_URL` to a disposable test database to run it
(otherwise it is skipped); it creates and drops its own uniquely named schema.
Never point this test at production. Production export itself remains read-only.
Apply the repository migrations to that disposable database first. Tests copy
`public.ref_flow_txs` and `public.ref_flow_trades` with their actual CHECK/NOT NULL
constraints and defaults; they do not create a simplified production schema.
Use an explicit PostgreSQL URL with user, port and database on localhost,
127.0.0.1 or ::1, without query parameters. The test strips inherited `PG*`
settings, pins the loopback address, disables password-file lookup and passes
passwords only via the child environment, never argv. In CI a missing URL fails.
The decoded user or database name must contain `test` (case-insensitive) to reject
ordinary production proxy URLs. This is an additional guard, not proof of isolation:
do not use a local proxy to production as the test endpoint, even if its user or
database name happens to contain `test`.

Rust tests use local HTTP mocks and pure validation fixtures for token orientation,
prices, timestamps, body limits and typed RPC parsing. Python tests exercise causal
baselines, fixed-input integer quotes, deadline latency, common-window censoring,
daily bootstrap, duplicate/conflict handling, malformed log wrappers and
reassembly of pretty-printed Fly log entries. No test
submits a transaction or needs a live market API.
