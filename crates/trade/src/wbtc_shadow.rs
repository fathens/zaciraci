use anyhow::{Context, Result, ensure};
use base64::{Engine, prelude::BASE64_STANDARD};
use chrono::Utc;
use common::config::{ConfigAccess, ConfigResolver};
use dex::pool_info::PoolInfoBared;
use logging::*;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use std::time::Duration;

const POOL_ID: u32 = 974;
const WBTC: &str = "2260fac5e5542a773aa44fbcfedf7c193bc2c599.factory.bridge.near";
const BODY_LIMIT: usize = 64 * 1024;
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
            Ok(Ok(())) => emit("worker_stopped", json!({})),
            Ok(Err(error)) => emit("worker_failed", json!({"error": bounded_error(&error)})),
            Err(error) => emit("worker_failed", json!({"error": error.to_string()})),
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
    let host = url.host_str().unwrap_or_default();
    ensure!(
        host != "near.org" && !host.ends_with(".near.org"),
        "Shared public NEAR RPC is forbidden"
    );
    for trading in trading_urls {
        if let Ok(trading) = reqwest::Url::parse(trading) {
            ensure!(
                trading.host_str() != url.host_str(),
                "Research RPC must use a separate host/quota from trading"
            );
        }
    }
    Ok(url)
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
    near_index: usize,
    pool: PoolInfoBared,
    btc: TimedBook,
    near: TimedBook,
}

fn evaluate(
    pool: PoolInfoBared,
    block: BlockHeader,
    btc: TimedBook,
    near: TimedBook,
    now: i64,
) -> Result<Observation> {
    ensure!(
        pool.pool_kind == "SIMPLE_POOL"
            && pool.token_account_ids.len() == 2
            && pool.amounts.len() == 2
            && pool.total_fee < 10000,
        "Unexpected pool configuration"
    );
    let near_index = pool
        .token_account_ids
        .iter()
        .position(|token| token.to_string() == "wrap.near")
        .context("Missing NEAR")?;
    ensure!(
        pool.token_account_ids[1 - near_index].to_string() == WBTC,
        "Missing WBTC"
    );
    ensure!(
        pool.amounts.iter().all(|amount| amount.0 > 0),
        "Empty reserve"
    );
    let pool_timestamp_ms = block.timestamp_nanosec.parse::<i64>()? / 1_000_000;
    ensure!(
        (0..=120_000).contains(&(now - pool_timestamp_ms)),
        "Stale/future pool"
    );
    for (sample, symbol) in [(&btc, "BTCUSDT"), (&near, "NEARUSDT")] {
        ensure!(sample.book.symbol == symbol, "Unexpected CEX symbol");
        let bid: f64 = sample.book.bid.parse()?;
        let ask: f64 = sample.book.ask.parse()?;
        ensure!(
            bid.is_finite() && ask.is_finite() && bid > 0.0 && ask >= bid,
            "Invalid book prices"
        );
        ensure!(
            (0..=5_000).contains(&(sample.received_at_ms - sample.requested_at_ms))
                && (0..=5_000).contains(&(now - sample.received_at_ms)),
            "Stale/future CEX retrieval"
        );
    }
    Ok(Observation {
        pool_id: POOL_ID,
        observed_at_ms: now,
        block_hash: block.hash,
        pool_timestamp_ms,
        near_index,
        pool,
        btc,
        near,
    })
}

async fn market(client: &reqwest::Client, url: &reqwest::Url, cex: &str) -> Result<Observation> {
    let args = BASE64_STANDARD.encode(serde_json::to_vec(&json!({"pool_id": POOL_ID}))?);
    let call: CallResult = rpc(client, url, "query", json!({"request_type": "call_function", "finality": "final", "account_id": "v2.ref-finance.near", "method_name": "get_pool", "args_base64": args})).await?;
    let pool = serde_json::from_slice(&call.result)?;
    let block: Block = rpc(client, url, "block", json!({"block_id": call.block_hash})).await?;
    ensure!(block.header.hash == call.block_hash, "Block hash mismatch");
    let (btc, near) =
        tokio::try_join!(book(client, cex, "BTCUSDT"), book(client, cex, "NEARUSDT"))?;
    evaluate(pool, block.header, btc, near, Utc::now().timestamp_millis())
}

async fn tick(client: &reqwest::Client, cfg: &impl ConfigAccess) -> Result<Option<Observation>> {
    if !cfg.wbtc_shadow_enabled() {
        return Ok(None);
    }
    let trading: Vec<_> = common::config::startup::get()
        .rpc_endpoints
        .iter()
        .map(|endpoint| endpoint.url.clone())
        .collect();
    let url = validate_endpoint(&cfg.wbtc_shadow_rpc_url(), &trading)?;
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

async fn run(cfg: ConfigResolver) -> Result<()> {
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
    interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    loop {
        interval.tick().await;
        match tick(&client, &cfg).await {
            Ok(Some(observation)) => emit(
                "market",
                json!({"session_id": session, "observation": observation}),
            ),
            Ok(None) => {}
            Err(error) => emit(
                "market_unavailable",
                json!({"session_id": session, "error": bounded_error(&error)}),
            ),
        }
    }
}

#[cfg(test)]
mod tests;
