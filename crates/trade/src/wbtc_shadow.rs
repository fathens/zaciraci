use anyhow::{Context, Result, ensure};
use chrono::Utc;
use dex::pool_info::{PoolInfo, PoolInfoBared};
use logging::*;
use serde_json::{Value, json};
use std::collections::VecDeque;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;
use tokio::sync::mpsc;

const WBTC: &str = "2260fac5e5542a773aa44fbcfedf7c193bc2c599.factory.bridge.near";
const CAPACITY: usize = 256;
const WINDOW_SECONDS: i64 = 138 * 60;
static SENDER: OnceLock<mpsc::Sender<Order>> = OnceLock::new();
static GENERATION: AtomicU64 = AtomicU64::new(0);

struct Order {
    id: String,
    batch: String,
    buy: bool,
    amount: u128,
    created: i64,
    generation: u64,
    route: Vec<u32>,
    samples: usize,
}

pub(crate) fn emit(event: &str, details: Value) {
    let log = DEFAULT.new(o!("function" => "wbtc_shadow"));
    info!(log, "wbtc shadow observation"; "shadow_market_event" => json!({
        "schema_version": 1, "event": event,
        "timestamp": Utc::now().to_rfc3339(), "details": details,
    }).to_string());
}

pub(crate) fn strategy_restarted() {
    let generation = GENERATION.fetch_add(1, Ordering::SeqCst) + 1;
    emit("strategy_reevaluation", json!({"generation": generation}));
}

pub(crate) fn track(id: String, batch: String, buy: bool, amount: u128, route: Vec<u32>) {
    let order = Order {
        id,
        batch,
        buy,
        amount,
        route,
        created: Utc::now().timestamp(),
        generation: GENERATION.load(Ordering::SeqCst),
        samples: 0,
    };
    emit(
        "registered",
        json!({"order_id": order.id, "batch_id": order.batch,
        "created": order.created, "generation": order.generation,
        "input_raw": order.amount.to_string(), "buy": order.buy, "pool_ids": order.route,
        "direct_974": order.route == [974], "signal_expires_at": null}),
    );
    if let Some(sender) = SENDER.get() {
        if let Err(error) = sender.try_send(order) {
            emit(
                "order_untracked",
                json!({"order_id": error.into_inner().id, "reason": "queue_full_or_closed"}),
            );
        }
    } else {
        emit(
            "order_untracked",
            json!({"order_id": order.id, "reason": "worker_not_started"}),
        );
    }
}

pub(crate) fn start() {
    let (sender, receiver) = mpsc::channel(CAPACITY);
    if SENDER.set(sender).is_ok() {
        tokio::spawn(async move {
            if let Err(error) = run(receiver).await {
                emit("worker_failed", json!({"error": error.to_string()}));
            }
        });
    }
}

#[derive(Default)]
struct Baseline(VecDeque<(i64, f64)>);

impl Baseline {
    fn observe(&mut self, now: i64, deviation: f64) -> Option<f64> {
        let bucket = now / 900;
        while self.0.front().is_some_and(|(old, _)| *old <= bucket - 672) {
            self.0.pop_front();
        }
        if self.0.back().is_some_and(|(last, _)| *last == bucket) {
            self.0.pop_back();
        }
        self.0.push_back((bucket, deviation));
        if self.0.len() < 96 {
            return None;
        }
        let mut values: Vec<_> = self.0.iter().map(|(_, value)| *value).collect();
        values.sort_by(f64::total_cmp);
        Some((values[(values.len() - 1) / 2] + values[values.len() / 2]) / 2.0)
    }
}

struct Market {
    pool: PoolInfo,
    near_index: usize,
    block_hash: String,
    pool_time: i64,
    cex_time: i64,
    fair: f64,
    deviation: f64,
}

async fn rpc(client: &reqwest::Client, method: &str, params: Value) -> Result<Value> {
    let response: Value = client
        .post("https://rpc.mainnet.near.org")
        .json(&json!({"jsonrpc": "2.0", "id": "wbtc-shadow", "method": method, "params": params}))
        .send()
        .await?
        .error_for_status()?
        .json()
        .await?;
    ensure!(
        response.get("error").is_none(),
        "RPC error: {}",
        response["error"]
    );
    Ok(response["result"].clone())
}

fn closed_price(rows: &Value, now_ms: i64) -> Result<(f64, i64)> {
    let candle = rows
        .as_array()
        .context("Expected candle array")?
        .iter()
        .filter(|row| row[6].as_i64().is_some_and(|time| time <= now_ms))
        .max_by_key(|row| row[6].as_i64())
        .context("No closed candle")?;
    let price: f64 = candle[4].as_str().context("Missing close")?.parse()?;
    ensure!(price.is_finite() && price > 0.0, "Invalid close");
    Ok((
        price,
        candle[6].as_i64().context("Missing close time")? / 1000,
    ))
}

async fn market(client: &reqwest::Client) -> Result<Market> {
    let response = rpc(client, "query", json!({"request_type": "call_function", "finality": "final",
        "account_id": "v2.ref-finance.near", "method_name": "get_pool", "args_base64": "eyJwb29sX2lkIjo5NzR9"})).await?;
    let bytes: Vec<u8> = serde_json::from_value(response["result"].clone())?;
    let bare: PoolInfoBared = serde_json::from_slice(&bytes)?;
    ensure!(
        bare.pool_kind == "SIMPLE_POOL"
            && bare.token_account_ids.len() == 2
            && bare.amounts.len() == 2
            && bare.total_fee < 10000,
        "Unexpected pool"
    );
    let near_index = bare
        .token_account_ids
        .iter()
        .position(|token| token.to_string() == "wrap.near")
        .context("Missing NEAR")?;
    ensure!(
        bare.token_account_ids[1 - near_index].to_string() == WBTC,
        "Missing WBTC"
    );
    let block_hash = response["block_hash"]
        .as_str()
        .context("Missing block hash")?
        .to_owned();
    let block = rpc(client, "block", json!({"block_id": block_hash})).await?;
    let pool_time: i64 = block["header"]["timestamp_nanosec"]
        .as_str()
        .context("Missing block time")?
        .parse::<i64>()?
        / 1_000_000_000;
    let fetch = |symbol| async move {
        client
            .get(format!(
                "https://api.binance.com/api/v3/klines?symbol={symbol}&interval=1m&limit=3"
            ))
            .send()
            .await?
            .error_for_status()?
            .json::<Value>()
            .await
    };
    let (btc, near) = tokio::try_join!(fetch("BTCUSDT"), fetch("NEARUSDT"))?;
    let now = Utc::now();
    let (btc, cex_time) = closed_price(&btc, now.timestamp_millis())?;
    let (near, near_time) = closed_price(&near, now.timestamp_millis())?;
    ensure!(near_time == cex_time, "Reference timestamps disagree");
    ensure!(
        [pool_time, cex_time]
            .iter()
            .all(|time| (0..=120).contains(&(now.timestamp() - time))),
        "Stale or future data"
    );
    let near_reserve = bare.amounts[near_index].0 as f64;
    let token_reserve = bare.amounts[1 - near_index].0 as f64;
    ensure!(near_reserve > 0.0 && token_reserve > 0.0, "Empty pool");
    let fair = btc / near;
    let deviation = (near_reserve / token_reserve / 1e16 / fair).ln() * 10000.0;
    ensure!(deviation.is_finite(), "Invalid deviation");
    Ok(Market {
        pool: PoolInfo::new(974, bare, now.naive_utc()),
        near_index,
        block_hash,
        pool_time,
        cex_time,
        fair,
        deviation,
    })
}

async fn run(mut receiver: mpsc::Receiver<Order>) -> Result<()> {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .build()?;
    let session = uuid::Uuid::new_v4().to_string();
    emit(
        "worker_started",
        json!({"session_id": session, "poll_seconds": 60,
        "window_seconds": WINDOW_SECONDS, "prior_session_orders": "censored_on_restart"}),
    );
    let mut orders: Vec<Order> = Vec::new();
    let mut baseline = Baseline::default();
    let mut interval = tokio::time::interval(Duration::from_secs(60));
    interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    loop {
        tokio::select! {
            Some(order) = receiver.recv() => {
                if orders.len() < CAPACITY {
                    orders.push(order);
                } else {
                    emit("order_untracked", json!({"order_id": order.id, "reason": "active_capacity"}));
                }
            }
            _ = interval.tick() => {
                let snapshot = tokio::time::timeout(Duration::from_secs(40), market(&client)).await;
                let now = Utc::now().timestamp();
                match snapshot {
                    Ok(Ok(market)) => {
                        let median = baseline.observe(now, market.deviation);
                        let relative = median.map(|value| market.deviation-value);
                        emit("market", json!({"session_id": session, "observed_at": now,
                            "block_hash": market.block_hash, "pool_timestamp": market.pool_time,
                            "cex_timestamp": market.cex_time, "fair_near_per_btc": market.fair,
                            "raw_deviation_bps": market.deviation, "signal_deviation_bps": relative,
                            "baseline_buckets": baseline.0.len(), "near_index": market.near_index,
                            "pool": market.pool.bare}));
                        for order in &mut orders {
                            let input = if order.buy { market.near_index } else { 1-market.near_index };
                            let output = market.pool.estimate_return(input.into(), order.amount, (1-input).into());
                            match output {
                                Ok(output) => {
                                    order.samples += 1;
                                    let within_one_near = if order.buy {
                                        order.amount <= 10u128.pow(24)
                                    } else {
                                        bigdecimal::BigDecimal::from(order.amount)
                                            * bigdecimal::BigDecimal::from(market.pool.bare.amounts[market.near_index].0)
                                            <= bigdecimal::BigDecimal::from(10u128.pow(24))
                                                * bigdecimal::BigDecimal::from(market.pool.bare.amounts[1-market.near_index].0)
                                    };
                                    emit("order_quote", json!({"session_id": session, "order_id": order.id,
                                        "observed_at": now, "elapsed_seconds": now-order.created,
                                        "block_hash": market.block_hash, "input_raw": order.amount.to_string(),
                                        "output_raw": output.to_string(), "signal_deviation_bps": relative,
                                        "within_one_near": within_one_near,
                                        "strategy_reevaluated": order.generation != GENERATION.load(Ordering::SeqCst),
                                        "direct_974": order.route == [974], "sample_number": order.samples}));
                                }
                                Err(error) => emit("order_quote_error", json!({"order_id": order.id, "error": error.to_string()})),
                            }
                        }
                    }
                    failure => emit("market_unavailable", json!({"session_id": session,
                        "error": match failure { Ok(Err(error)) => error.to_string(), _ => "request_timeout".to_owned() },
                        "active_orders": orders.len()})),
                }
                orders.retain(|order| {
                    if now-order.created >= WINDOW_SECONDS {
                        emit("observation_finished", json!({"order_id": order.id, "samples": order.samples,
                            "elapsed_seconds": now-order.created, "reason": "window_ended"}));
                        false
                    } else { true }
                });
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn baseline_counts_buckets_not_polls_and_expires() {
        let mut baseline = Baseline::default();
        for poll in 0..900 {
            assert_eq!(baseline.observe(poll, 1.0), None);
        }
        assert_eq!(baseline.0.len(), 1);
        for bucket in 1..96 {
            baseline.observe(bucket * 900, 3.0);
        }
        assert_eq!(baseline.observe(95 * 900 + 60, 3.0), Some(3.0));
        assert_eq!(baseline.observe(800 * 900, 7.0), None);
        assert_eq!(baseline.0.len(), 1);
    }

    #[test]
    fn price_uses_closed_candle_and_rejects_invalid_prices() {
        let rows = json!([[0, 0, 0, 0, "10", 0, 999], [0, 0, 0, 0, "9999", 0, 1999]]);
        assert_eq!(closed_price(&rows, 1000).unwrap(), (10.0, 0));
        assert!(closed_price(&rows, 500).is_err());
        assert!(closed_price(&json!([[0, 0, 0, 0, "NaN", 0, 999]]), 1000).is_err());
    }
}
