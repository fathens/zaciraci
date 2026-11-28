# WBTC execution shadow collection

The backend starts a read-only collector alongside trading. Every minute it reads
Ref pool 974 at a finalized block and closed BTCUSDT/NEARUSDT candles. Observations
older than 120 seconds, mismatched candle timestamps and unexpected pool tokens are
rejected and logged. Requests have a 40-second overall deadline. No account key or
transaction method is used by this collector.

At each WBTC/wNEAR order, trading queues the original integer input amount and
order ID without waiting for the collector. Every subsequent market observation
quotes that same amount. Collection runs for 138 minutes (120-minute maximum wait,
15-minute modeled execution delay and a polling margin). Orders retain their
actual route; analysis only compares orders whose original route was pool 974.
The observations are hypothetical quotes, not a simulation of the effect that
withholding the original trade would have had on subsequent reserves.

## Signal validity and missing observations

The strategy has no explicit order-expiry contract. A strategy reevaluation emits
a generation marker. Samples after it are labelled `strategy_reevaluated`, and the
analyzer censors those comparisons rather than inventing an expiry or cancellation.
Submission/confirmation errors are retained; the analyzer requires confirmation
of the original trade. Execution behavior is unchanged.

The rolling baseline uses up to seven days of distinct 15-minute buckets with at
least 96 buckets. Multiple minute polls cannot count as extra history. During
warmup, raw prices and same-input quotes are collected from the first minute, but
the relative-deviation rule is not scored. This is part of the planned initial
history-collection phase, not a completed day of rule evaluation.

Restart creates a new session and restarts baseline warmup. In-memory active orders
are not recovered; registrations without a complete follow-up are counted as
incomplete. Network gaps, exhausted queues and worker failures have explicit events.
The bounded queue and active-order limit are both 256. No missing observation is
converted to a zero-return trade.

## Four-week run

1. Before deploying, start durable log capture on an always-on machine with the Fly
   CLI authenticated. JSON application logging and info messages must be enabled
   (the current Fly configuration uses info and JSON is the application default).
   Fly's live log stream alone is not an eight-week archive.
2. Deploy through the normal single-instance procedure. This change does not add a
   Fly machine or deploy automatically. Check `worker_started`, minute `market`
   events and `baseline_buckets`. Regional API failures appear as
   `market_unavailable` and must be resolved before counting usable collection days.
3. On real WBTC orders check matching `quote`, `registered`, `submitted`,
   `confirmed`, `order_quote` and `observation_finished` IDs. The market stream is
   collected even when there are no WBTC orders.
4. Inspect gaps and order counts in the first two days; accumulate initial history
   during the first week; compare the remaining weeks. Keep files for eight weeks.
   Sparse orders or prolonged outages require extending the experiment.

```sh
python crates/trade/tools/capture_wbtc_logs.py --app zaciraci --directory /durable/path/wbtc-shadow
```

The archive helper reconnects after stream termination, records disconnects and
rotates files daily in UTC. Reconnection does not guarantee recovery of missed
events. Run it under a service supervisor on persistent storage; it is not started
by this patch. Duplicate replayed events are removed during analysis.

```sh
python crates/trade/tools/analyze_wbtc_shadow.py /durable/path/wbtc-shadow/*.jsonl > comparison.json
```

The report compares immediate, 30-, 60- and 120-minute caps with equal 15-minute
execution latency. Decisions begin at the first observation within 120 seconds of
registration. It reports each policy's completion/censoring counts and a common
order cohort for fair comparison. A gap greater than 120 seconds, missing initial
data, warmup, missing confirmation or strategy reevaluation prevents scoring.
Reports with no eligible orders return null, not a claimed zero improvement.

The research limit is 1 NEAR equivalent at the first observation. Logs preserve
larger original orders for diagnosis; analysis counts them as outside research size.
Gas, counterfactual market impact and portfolio opportunity cost remain unmodeled.

## Local checks

```sh
cargo test -p trade --lib wbtc_shadow::tests --offline
python -m unittest discover -s crates/trade/tools -p 'test_*.py'
```
