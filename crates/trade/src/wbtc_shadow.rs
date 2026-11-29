//! Mainnet-only, opt-in WBTC market research; no order execution.
//! Remove or renew by 2027-01-31. Runbook: research/wbtc_shadow/README.md.
use anyhow::{Context, Result, ensure};
use base64::{Engine, prelude::BASE64_STANDARD};
use chrono::Utc;
use common::config::{ConfigAccess, ConfigResolver};
use common::types::TokenAccount;
use dex::pool_info::PoolInfoBared;
use logging::*;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use std::{convert::Infallible, net::IpAddr, sync::LazyLock, time::Duration};

const POOL_ID: u32 = 974;
const REF_CONTRACT: &str = "v2.ref-finance.near";
static WNEAR_MAINNET: LazyLock<TokenAccount> =
    LazyLock::new(|| "wrap.near".parse().expect("mainnet wrapped NEAR account"));
const WBTC: &str = "2260fac5e5542a773aa44fbcfedf7c193bc2c599.factory.bridge.near";
static WBTC_TOKEN: LazyLock<TokenAccount> = LazyLock::new(|| WBTC.parse().expect("WBTC account"));
const BODY_LIMIT: usize = 64 * 1024;
const EVENT_LIMIT: usize = 8 * 1024;
const POLL_SECONDS: u64 = 60;

fn emit(event: &str, details: Value) {
    let log = DEFAULT.new(o!("function" => "wbtc_shadow"));
    info!(log, "wbtc market research"; "shadow_market_event" => json!({
        "schema_version": 2, "event": event,
        "timestamp": Utc::now().to_rfc3339(), "details": details,
    }).to_string());
}

pub(crate) fn start(cfg: ConfigResolver) {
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
    format!("{error:#}").chars().take(1024).collect()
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
    error: Option<Value>,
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

#[derive(Clone, Debug, Deserialize, Serialize)]
struct Book {
    symbol: String,
    #[serde(rename = "bidPrice")]
    bid: String,
    #[serde(rename = "askPrice")]
    ask: String,
}

#[derive(Clone, Debug, Serialize)]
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
    if !(0..=120_000).contains(&(now - observation.pool_timestamp_ms)) {
        return Err(Rejection::PoolAge);
    }
    for (sample, symbol) in [
        (&observation.btc, "BTCUSDT"),
        (&observation.near, "NEARUSDT"),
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
        if !(0..=5_000).contains(&(sample.received_at_ms - sample.requested_at_ms))
            || !(0..=5_000).contains(&(now - sample.received_at_ms))
        {
            return Err(Rejection::BookAge);
        }
    }
    Ok(())
}

fn safe_observation(value: &Value) -> bool {
    match value {
        Value::String(value) => value.len() <= 64,
        Value::Array(values) => values.len() <= 8 && values.iter().all(safe_observation),
        Value::Object(values) => values.len() <= 32 && values.values().all(safe_observation),
        _ => true,
    }
}

fn observation_event(
    observation: &Observation,
    session: &str,
    scheduled_at_ms: i64,
    requested_at_ms: i64,
) -> (&'static str, Value) {
    let raw = serde_json::to_value(observation).expect("serializable observation");
    let mut details = json!({"session_id":session, "scheduled_at_ms":scheduled_at_ms, "requested_at_ms":requested_at_ms});
    if !safe_observation(&raw) || raw.to_string().len() > EVENT_LIMIT - 1024 {
        details["reason"] = json!(Rejection::ObservationLimit);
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
    let call: CallResult = rpc(client, url, "query", json!({"request_type": "call_function", "finality": "final", "account_id": REF_CONTRACT, "method_name": "get_pool", "args_base64": args})).await?;
    let pool = serde_json::from_slice(&call.result)?;
    let block: Block = rpc(client, url, "block", json!({"block_id": call.block_hash})).await?;
    ensure!(block.header.hash == call.block_hash, "Block hash mismatch");
    let (btc, near) =
        tokio::try_join!(book(client, cex, "BTCUSDT"), book(client, cex, "NEARUSDT"))?;
    assemble(pool, block.header, btc, near, Utc::now().timestamp_millis())
}

async fn tick(
    client: &reqwest::Client,
    cfg: &impl ConfigAccess,
    research_url: &str,
    trading: &[String],
) -> Result<Option<Observation>> {
    if !cfg.wbtc_shadow_enabled() {
        return Ok(None);
    }
    let url = validate_endpoint(research_url, trading)?;
    let observation = tokio::time::timeout(
        Duration::from_secs(40),
        market(client, &url, "https://api.binance.com"),
    )
    .await
    .context("Market request timed out")??;
    if !cfg.wbtc_shadow_enabled() {
        return Ok(None);
    }
    Ok(Some(observation))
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

fn record_collection_state(previous: &mut Option<bool>, enabled: bool, session: &str) {
    if let Some(event) = collection_transition(previous, enabled) {
        emit(
            event,
            json!({"session_id":session, "effective_at_ms":Utc::now().timestamp_millis()}),
        );
    }
}

async fn run(cfg: ConfigResolver) -> Result<Infallible> {
    let startup = common::config::startup::get();
    let trading: Vec<_> = startup
        .rpc_endpoints
        .iter()
        .map(|endpoint| endpoint.url.clone())
        .collect();
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .redirect(reqwest::redirect::Policy::none())
        .build()?;
    let session = uuid::Uuid::new_v4().to_string();
    emit(
        "worker_started",
        json!({"session_id": session, "poll_seconds": POLL_SECONDS, "enabled": cfg.wbtc_shadow_enabled()}),
    );
    let mut interval = tokio::time::interval(Duration::from_secs(POLL_SECONDS));
    let anchor = tokio::time::Instant::now();
    let anchor_ms = Utc::now().timestamp_millis();
    interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut collection_state = None;
    loop {
        let scheduled = interval.tick().await;
        let scheduled_at_ms =
            anchor_ms + scheduled.saturating_duration_since(anchor).as_millis() as i64;
        let requested_at_ms = Utc::now().timestamp_millis();
        record_collection_state(&mut collection_state, cfg.wbtc_shadow_enabled(), &session);
        match tick(
            &client,
            &cfg,
            startup.wbtc_shadow_rpc_url.expose(),
            &trading,
        )
        .await
        {
            Ok(Some(observation)) => {
                let (event, details) =
                    observation_event(&observation, &session, scheduled_at_ms, requested_at_ms);
                emit(event, details);
            }
            Ok(None) => {}
            Err(error) => emit(
                "market_unavailable",
                json!({"session_id": session, "scheduled_at_ms":scheduled_at_ms, "requested_at_ms":requested_at_ms, "error": bounded_error(&error)}),
            ),
        }
        record_collection_state(&mut collection_state, cfg.wbtc_shadow_enabled(), &session);
    }
}

#[cfg(test)]
mod tests;
