//! Mainnet-only, opt-in WBTC market research; no order execution.
//! Remove or renew by 2027-01-31. Runbook: research/wbtc_shadow/README.md.
use anyhow::{Context, Result, ensure};
use base64::{Engine, prelude::BASE64_STANDARD};
use chrono::{TimeDelta, Utc};
use common::config::{ConfigAccess, ConfigResolver};
use common::types::TokenAccount;
use dex::pool_info::PoolInfoBared;
use logging::*;
use serde::{
    Deserialize, Serialize,
    de::{DeserializeOwned, IgnoredAny},
};
use serde_json::{Value, json};
use std::{convert::Infallible, net::IpAddr, sync::LazyLock, time::Duration};

const POOL_ID: u32 = 974;
const REF_CONTRACT: &str = "v2.ref-finance.near";
const CEX_BASE: &str = "https://api.binance.com";
const BTC_SYMBOL: &str = "BTCUSDT";
const NEAR_SYMBOL: &str = "NEARUSDT";
static WNEAR_MAINNET: LazyLock<TokenAccount> =
    LazyLock::new(|| "wrap.near".parse().expect("mainnet wrapped NEAR account"));
const WBTC: &str = "2260fac5e5542a773aa44fbcfedf7c193bc2c599.factory.bridge.near";
static WBTC_TOKEN: LazyLock<TokenAccount> = LazyLock::new(|| WBTC.parse().expect("WBTC account"));
const BODY_LIMIT: usize = 64 * 1024;
const EVENT_LIMIT: usize = 8 * 1024;
const RAW_LIMIT: usize = EVENT_LIMIT - 1024;
const STRING_LIMIT: usize = 64;
const ARRAY_LIMIT: usize = 8;
const OBJECT_LIMIT: usize = 32;
const ERROR_LIMIT: usize = 1024;
const MAX_POOL_AGE: TimeDelta = TimeDelta::seconds(120);
const MAX_BOOK_AGE: TimeDelta = TimeDelta::seconds(5);
const POLL_SECONDS: u64 = 60;

fn emit(event: &str, details: Value) {
    let log = DEFAULT.new(o!("component" => "wbtc_shadow"));
    info!(log, "wbtc market research"; "shadow_market_event" => json!({
        "schema_version": 2, "event": event,
        "timestamp": Utc::now().to_rfc3339(), "details": details,
    }).to_string());
}

pub(crate) fn start(cfg: ConfigResolver) {
    start_on_network(cfg, common::config::startup::get().is_mainnet);
}

fn start_on_network(cfg: ConfigResolver, is_mainnet: bool) {
    if !is_mainnet {
        emit(
            "worker_skipped",
            json!({"reason":"mainnet_only", "is_mainnet":false}),
        );
        return;
    }
    tokio::spawn(async move {
        let worker = tokio::spawn(run(cfg));
        match worker.await {
            Ok(Ok(never)) => match never {},
            Ok(Err(error)) => emit("worker_failed", json!({"error": bounded_error(&error)})),
            Err(error) => emit(
                "worker_failed",
                json!({"error": bounded_error(&error.into())}),
            ),
        }
    });
}

fn bounded_error(error: &anyhow::Error) -> String {
    format!("{error:#}").chars().take(ERROR_LIMIT).collect()
}

fn validate_endpoint(value: &str, trading_urls: &[String]) -> Result<reqwest::Url> {
    let url = reqwest::Url::parse(value).context("Configure a dedicated WBTC_SHADOW_RPC_URL")?;
    ensure!(
        url.scheme() == "https" && url.host_str().is_some(),
        "Research RPC requires HTTPS"
    );
    ensure!(
        url.username().is_empty() && url.password().is_none(),
        "RPC userinfo is forbidden"
    );
    let host = normalized_host(&url)?;
    ensure!(
        host.trim_matches(['[', ']']).parse::<IpAddr>().is_err(),
        "RPC IP literals are forbidden"
    );
    ensure!(
        host != "near.org" && !host.ends_with(".near.org"),
        "Shared public NEAR RPC is forbidden"
    );
    for trading in trading_urls {
        let trading = reqwest::Url::parse(trading).context("Invalid trading RPC configuration")?;
        ensure!(
            normalized_host(&trading)? != host,
            "Research RPC must use a separate host/quota from trading"
        );
    }
    Ok(url)
}

fn normalized_host(url: &reqwest::Url) -> Result<&str> {
    let host = url
        .host_str()
        .context("RPC host is required")?
        .trim_end_matches('.');
    ensure!(!host.is_empty(), "RPC host is required");
    Ok(host)
}

async fn read_json<T: DeserializeOwned>(request: reqwest::RequestBuilder) -> Result<T> {
    // without_url preserves the source chain; recheck host/key leakage when changing TLS backends.
    let mut response = request
        .send()
        .await
        .map_err(reqwest::Error::without_url)?
        .error_for_status()
        .map_err(reqwest::Error::without_url)?;
    ensure!(
        response.content_length().unwrap_or(0) <= BODY_LIMIT as u64,
        "HTTP body too large"
    );
    let mut body = Vec::new();
    while let Some(chunk) = response
        .chunk()
        .await
        .map_err(reqwest::Error::without_url)?
    {
        ensure!(
            body.len() + chunk.len() <= BODY_LIMIT,
            "HTTP body too large"
        );
        body.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&body).context("Invalid JSON response")
}

#[derive(Deserialize)]
struct RpcResponse<T> {
    result: Option<T>,
    error: Option<IgnoredAny>,
}

async fn rpc<T: DeserializeOwned>(
    client: &reqwest::Client,
    url: &reqwest::Url,
    method: &str,
    params: Value,
) -> Result<T> {
    let response: RpcResponse<T> =
        read_json(client.post(url.clone()).json(
            &json!({"jsonrpc": "2.0", "id": "wbtc-shadow", "method": method, "params": params}),
        ))
        .await
        .with_context(|| format!("NEAR RPC {method}"))?;
    ensure!(
        response.error.is_none(),
        "NEAR RPC {method} returned an error"
    );
    response.result.context("Missing RPC result")
}

#[derive(Deserialize)]
struct CallResult {
    result: Vec<u8>,
    block_hash: String,
}
#[derive(Deserialize)]
struct Block {
    header: BlockHeader,
}
#[derive(Deserialize)]
struct BlockHeader {
    hash: String,
    timestamp_nanosec: String,
}

#[derive(Debug, Deserialize, Serialize)]
struct Book {
    symbol: String,
    #[serde(rename = "bidPrice")]
    bid: String,
    #[serde(rename = "askPrice")]
    ask: String,
}

#[derive(Debug, Serialize)]
struct TimedBook {
    book: Book,
    requested_at_ms: i64,
    received_at_ms: i64,
}

async fn book(client: &reqwest::Client, base: &str, symbol: &str) -> Result<TimedBook> {
    let requested_at_ms = Utc::now().timestamp_millis();
    let book = read_json(
        client
            .get(format!("{base}/api/v3/ticker/bookTicker"))
            .query(&[("symbol", symbol)]),
    )
    .await?;
    Ok(TimedBook {
        book,
        requested_at_ms,
        received_at_ms: Utc::now().timestamp_millis(),
    })
}

#[derive(Serialize)]
struct Observation {
    pool_id: u32,
    observed_at_ms: i64,
    block_hash: String,
    pool_timestamp_ms: i64,
    near_index: Option<usize>,
    pool: PoolInfoBared,
    btc: TimedBook,
    near: TimedBook,
}

fn assemble(
    pool: PoolInfoBared,
    block: BlockHeader,
    btc: TimedBook,
    near: TimedBook,
    now: i64,
) -> Result<Observation> {
    let near_index = match pool.token_account_ids.as_slice() {
        [first, second] if first == &*WNEAR_MAINNET && second == &*WBTC_TOKEN => Some(0),
        [first, second] if first == &*WBTC_TOKEN && second == &*WNEAR_MAINNET => Some(1),
        _ => None,
    };
    Ok(Observation {
        pool_id: POOL_ID,
        observed_at_ms: now,
        block_hash: block.hash,
        pool_timestamp_ms: block
            .timestamp_nanosec
            .parse::<i64>()
            .context("Invalid block timestamp")?
            / 1_000_000,
        near_index,
        pool,
        btc,
        near,
    })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum Rejection {
    PoolConfiguration,
    EmptyReserve,
    PoolAge,
    BookSymbol,
    BookPrice,
    BookAge,
    /// Event serialization/size limit, not an observation-quality failure.
    ObservationLimit,
}

fn validate_observation(observation: &Observation) -> std::result::Result<(), Rejection> {
    let pool = &observation.pool;
    let now = observation.observed_at_ms;
    if pool.pool_kind != "SIMPLE_POOL"
        || pool.amounts.len() != 2
        || pool.total_fee >= dex::FEE_DIVISOR
        || observation.near_index.is_none()
    {
        return Err(Rejection::PoolConfiguration);
    }
    if pool.amounts.iter().any(|amount| amount.0 == 0) {
        return Err(Rejection::EmptyReserve);
    }
    if !(0..=MAX_POOL_AGE.num_milliseconds()).contains(&(now - observation.pool_timestamp_ms)) {
        return Err(Rejection::PoolAge);
    }
    for (sample, symbol) in [
        (&observation.btc, BTC_SYMBOL),
        (&observation.near, NEAR_SYMBOL),
    ] {
        if sample.book.symbol != symbol {
            return Err(Rejection::BookSymbol);
        }
        let bid = sample
            .book
            .bid
            .parse::<f64>()
            .map_err(|_| Rejection::BookPrice)?;
        let ask = sample
            .book
            .ask
            .parse::<f64>()
            .map_err(|_| Rejection::BookPrice)?;
        if !bid.is_finite() || !ask.is_finite() || bid <= 0.0 || ask < bid {
            return Err(Rejection::BookPrice);
        }
        if !(0..=MAX_BOOK_AGE.num_milliseconds())
            .contains(&(sample.received_at_ms - sample.requested_at_ms))
            || !(0..=MAX_BOOK_AGE.num_milliseconds()).contains(&(now - sample.received_at_ms))
        {
            return Err(Rejection::BookAge);
        }
    }
    Ok(())
}

fn within_field_limits(value: &Value) -> bool {
    match value {
        Value::String(value) => value.len() <= STRING_LIMIT,
        Value::Array(values) => {
            values.len() <= ARRAY_LIMIT && values.iter().all(within_field_limits)
        }
        Value::Object(values) => {
            values.len() <= OBJECT_LIMIT && values.values().all(within_field_limits)
        }
        _ => true,
    }
}

fn within_event_limits(value: &Value) -> bool {
    within_field_limits(value) && value.to_string().len() <= RAW_LIMIT
}

fn observation_event(
    observation: &Observation,
    session: &str,
    scheduled_at_ms: i64,
    requested_at_ms: i64,
) -> (&'static str, Value) {
    let mut details = json!({
        "session_id": session,
        "scheduled_at_ms": scheduled_at_ms,
        "requested_at_ms": requested_at_ms,
    });
    let Ok(raw) = serde_json::to_value(observation) else {
        details["reason"] = json!(Rejection::ObservationLimit);
        return ("market_rejected", details);
    };
    if !within_event_limits(&raw) {
        details["reason"] = json!(Rejection::ObservationLimit);
        if let Err(reason) = validate_observation(observation) {
            details["quality_reason"] = json!(reason);
        }
        return ("market_rejected", details);
    }
    details["observation"] = raw;
    if let Err(reason) = validate_observation(observation) {
        details["reason"] = json!(reason);
        ("market_rejected", details)
    } else {
        ("market", details)
    }
}

async fn market(client: &reqwest::Client, url: &reqwest::Url, cex: &str) -> Result<Observation> {
    let args = BASE64_STANDARD.encode(serde_json::to_vec(&json!({"pool_id": POOL_ID}))?);
    let params = json!({
        "request_type": "call_function",
        "finality": "final",
        "account_id": REF_CONTRACT,
        "method_name": "get_pool",
        "args_base64": args,
    });
    let call: CallResult = rpc(client, url, "query", params).await?;
    let pool = serde_json::from_slice(&call.result)?;
    let block: Block = rpc(client, url, "block", json!({"block_id": call.block_hash})).await?;
    ensure!(block.header.hash == call.block_hash, "Block hash mismatch");
    let (btc, near) = tokio::try_join!(
        book(client, cex, BTC_SYMBOL),
        book(client, cex, NEAR_SYMBOL)
    )?;
    assemble(pool, block.header, btc, near, Utc::now().timestamp_millis())
}

async fn tick(
    client: &reqwest::Client,
    endpoint: &std::result::Result<reqwest::Url, String>,
    cex: &str,
) -> Result<Observation> {
    let url = endpoint
        .as_ref()
        .map_err(|message| anyhow::anyhow!("{message}"))?;
    tokio::time::timeout(Duration::from_secs(40), market(client, url, cex))
        .await
        .context("Market request timed out")?
}

fn collection_transition(previous: &mut Option<bool>, enabled: bool) -> Option<&'static str> {
    if *previous == Some(enabled) {
        return None;
    }
    *previous = Some(enabled);
    Some(if enabled {
        "collection_enabled"
    } else {
        "collection_disabled"
    })
}

fn collection_details(session: &str, effective_at_ms: i64) -> Value {
    json!({"session_id":session, "effective_at_ms":effective_at_ms})
}

fn unavailable_event(
    session: &str,
    scheduled_at_ms: i64,
    requested_at_ms: i64,
    error: &anyhow::Error,
) -> (&'static str, Value) {
    (
        "market_unavailable",
        json!({
            "session_id": session,
            "scheduled_at_ms": scheduled_at_ms,
            "requested_at_ms": requested_at_ms,
            "error": bounded_error(error),
        }),
    )
}

fn record_collection_state(
    previous: &mut Option<bool>,
    enabled: bool,
    session: &str,
    effective_at_ms: i64,
) {
    if let Some(event) = collection_transition(previous, enabled) {
        emit(event, collection_details(session, effective_at_ms));
    }
}

async fn run(cfg: ConfigResolver) -> Result<Infallible> {
    let startup = common::config::startup::get();
    let trading: Vec<_> = startup
        .rpc_endpoints
        .iter()
        .map(|endpoint| endpoint.url.clone())
        .collect();
    let endpoint = validate_endpoint(startup.wbtc_shadow_rpc_url.expose(), &trading)
        .map_err(|error| bounded_error(&error));
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .redirect(reqwest::redirect::Policy::none())
        .build()?;
    let session = uuid::Uuid::new_v4().to_string();
    emit(
        "worker_started",
        json!({"session_id": session, "poll_seconds": POLL_SECONDS, "is_mainnet":true}),
    );
    let mut interval = tokio::time::interval(Duration::from_secs(POLL_SECONDS));
    interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut collection_state = None;
    loop {
        let scheduled = interval.tick().await;
        let requested_at = Utc::now();
        let lag =
            TimeDelta::from_std(tokio::time::Instant::now().saturating_duration_since(scheduled))
                .context("Polling clock duration out of range")?;
        let scheduled_at_ms = (requested_at - lag).timestamp_millis();
        let requested_at_ms = requested_at.timestamp_millis();
        let enabled_before = cfg.wbtc_shadow_enabled();
        record_collection_state(
            &mut collection_state,
            enabled_before,
            &session,
            requested_at_ms,
        );
        if !enabled_before {
            continue;
        }
        let result = tick(&client, &endpoint, CEX_BASE).await;
        let enabled_after = cfg.wbtc_shadow_enabled();
        record_collection_state(
            &mut collection_state,
            enabled_after,
            &session,
            Utc::now().timestamp_millis(),
        );
        if !enabled_after {
            continue;
        }
        match result {
            Ok(observation) => {
                let (event, details) =
                    observation_event(&observation, &session, scheduled_at_ms, requested_at_ms);
                emit(event, details);
            }
            Err(error) => {
                let (event, details) =
                    unavailable_event(&session, scheduled_at_ms, requested_at_ms, &error);
                emit(event, details);
            }
        }
    }
}

#[cfg(test)]
mod tests;
