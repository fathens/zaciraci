# WBTC market timing experiment (schema 2)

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
  >=150-minute observation window. Gaps >120 seconds, incomplete windows and
  baseline warmup are counted, not assigned zero. This is conservative: outages can
  still bias the observed cohort, so report coverage before interpreting returns.
- Hourly orders overlap. Uncertainty uses 2,000 deterministic circular bootstrap
  draws with three-calendar-day blocks, preserving zero-observation calendar days.
  Fewer than 14 observed days yields no SE/CI. This does not guarantee independence
  or protect against repeated parameter selection. Freeze a candidate and obtain
  a new holdout before claiming generalization.
- Latest bookTicker replaces closed candles. Local request/receive times measure
  transport freshness, **not exchange event time**; quote skew/staleness can remain.
  Collector rejects requests or retained books older than five seconds. The raw
  pool block can be up to 120 seconds old; analysis defaults to a stricter 30 seconds.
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
  errors are counted per stream connection instead of producing a log per line.

## Enable, stop and retire

Default settings:

| Key | Default | Meaning |
|---|---|---|
| `WBTC_SHADOW_ENABLED` | `false` | Per-tick collection gate, through ConfigResolver |
| `WBTC_SHADOW_RPC_URL` | empty | Required HTTPS research RPC; separate host/quota |

Use the existing runtime config mechanism to set the URL and enable collection.
No endpoints, credentials, Fly deployments or production settings are changed by
this patch. There are no wallet, signing, execution or simulation dependencies in
the collector. Binance's public endpoint remains the reference-price source.

Before enablement, start the archive helper on durable storage with authenticated
Fly CLI. Enable JSON info logs. Keep the existing single Fly instance.

```sh
python research/wbtc_shadow/capture_wbtc_logs.py --app zaciraci --directory /durable/path/wbtc-shadow
```

Verify minute `market` events and inspect `market_unavailable`/`worker_failed`.
Only schema 2 market observations are accepted by this analyzer. Schema 1 output
from the previous design is intentionally not mixed into the new experiment.

Plan four weeks from healthy collection, with the first week used to verify data
and accumulate history. The baseline uses at most 672 distinct 15-minute buckets
and requires 96; every observation is calculated causally using only samples known
at that time. Raw history can span process restarts if timestamps remain valid.
Retain exported logs for eight weeks. Disable the flag after four weeks unless an
extension is explicitly recorded. Review and remove or renew this research feature
by **2027-01-31**; the date is an operational deadline, not an automatic deletion.

## Analysis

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

## Validation

```sh
cargo test --manifest-path crates/common/Cargo.toml test_wbtc_shadow --offline
cargo test -p trade --lib wbtc_shadow::tests --offline
python -m unittest discover -s research/wbtc_shadow -p 'test_*.py'
```

Rust tests use local HTTP mocks and pure validation fixtures for token orientation,
prices, timestamps, body limits and typed RPC parsing. Python tests exercise causal
baselines, fixed-input integer quotes, deadline latency, common-window censoring,
daily bootstrap, duplicate/conflict handling and malformed log wrappers. No test
submits a transaction or needs a live market API.
