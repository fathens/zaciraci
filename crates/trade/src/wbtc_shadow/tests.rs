use super::*;
use common::config::MockConfig;

fn evaluate(
    pool: PoolInfoBared,
    block: BlockHeader,
    btc: TimedBook,
    near: TimedBook,
    now: i64,
) -> Result<Observation> {
    let observation = assemble(pool, block, btc, near, now)?;
    validate_observation(&observation).map_err(|reason| anyhow::anyhow!("{reason:?}"))?;
    Ok(observation)
}

fn pool() -> PoolInfoBared {
    serde_json::from_value(
        json!({"pool_kind":"SIMPLE_POOL", "token_account_ids":[WBTC,"wrap.near"],
        "amounts":["100000000","1000000000000000000000000000"], "total_fee":30,
        "shares_total_supply":"1", "amp":0}),
    )
    .unwrap()
}

fn timed(symbol: &str, now: i64) -> TimedBook {
    TimedBook {
        book: Book {
            symbol: symbol.into(),
            bid: "10".into(),
            ask: "11".into(),
        },
        requested_at_ms: now - 100,
        received_at_ms: now,
    }
}

fn header(now: i64) -> BlockHeader {
    BlockHeader {
        hash: "block".into(),
        timestamp_nanosec: (now * 1_000_000).to_string(),
    }
}

#[test]
fn raw_observation_preserves_reserves_and_books_without_derived_prices() {
    let now = 1_000_000;
    let observation = evaluate(
        pool(),
        header(now),
        timed("BTCUSDT", now),
        timed("NEARUSDT", now),
        now,
    )
    .unwrap();
    let raw = serde_json::to_value(observation).unwrap();
    assert_eq!(raw["near_index"], 1);
    assert_eq!(raw["pool"]["amounts"][1], "1000000000000000000000000000");
    assert!(raw.get("fair").is_none());
    let mut reversed = pool();
    reversed.token_account_ids.reverse();
    reversed.amounts.reverse();
    assert_eq!(
        evaluate(
            reversed,
            header(now),
            timed("BTCUSDT", now),
            timed("NEARUSDT", now),
            now
        )
        .unwrap()
        .near_index,
        Some(0)
    );
}

#[test]
fn rejects_wrong_pools_timestamps_and_prices() {
    let now = 1_000_000;
    for mutation in 0..6 {
        let mut invalid = pool();
        match mutation {
            0 => invalid.pool_kind = "STABLE_SWAP".into(),
            1 => {
                invalid.amounts.pop();
            }
            2 => invalid.total_fee = 10000,
            3 => invalid.amounts[0].0 = 0,
            4 => invalid.token_account_ids[0] = "wrong.near".parse().unwrap(),
            _ => invalid.token_account_ids[1] = "wrong.near".parse().unwrap(),
        }
        assert!(
            evaluate(
                invalid,
                header(now),
                timed("BTCUSDT", now),
                timed("NEARUSDT", now),
                now
            )
            .is_err()
        );
    }
    for timestamp in [now - 120001, now + 1] {
        assert!(
            evaluate(
                pool(),
                header(timestamp),
                timed("BTCUSDT", now),
                timed("NEARUSDT", now),
                now
            )
            .is_err()
        );
    }
    for mutation in 0..7 {
        let mut btc = timed("BTCUSDT", now);
        match mutation {
            0 => btc.book.bid = "NaN".into(),
            1 => btc.book.ask = "9".into(),
            2 => btc.book.symbol = "OTHER".into(),
            3 => btc.received_at_ms = now + 1,
            4 => btc.requested_at_ms = now - 5001,
            5 => {
                btc.received_at_ms = now - 5001;
                btc.requested_at_ms = now - 5100;
            }
            _ => btc.book.bid = "0".into(),
        }
        assert!(evaluate(pool(), header(now), btc, timed("NEARUSDT", now), now).is_err());
    }
}

#[test]
fn dedicated_endpoint_is_required() {
    for endpoint in [
        "",
        "http://research.example",
        "https://rpc.mainnet.near.org",
        "https://user:secret@research.example",
        "https://near.org",
        "https://rpc.mainnet.near.org./",
        "https://127.0.0.1",
        "https://[::1]",
        "https://2130706433",
    ] {
        assert!(validate_endpoint(endpoint, &[]).is_err());
    }
    assert!(
        validate_endpoint(
            "https://rpc.example/research",
            &["https://rpc.example/trading".into()]
        )
        .is_err()
    );
    assert!(
        validate_endpoint(
            "https://research.example",
            &["https://trade.example".into()]
        )
        .is_ok()
    );
    let error = anyhow::anyhow!("x".repeat(2000)).context("outer context");
    assert!(bounded_error(&error).starts_with("outer context:"));
    assert_eq!(bounded_error(&error).len(), 1024);
}

#[test]
fn endpoint_aliases_and_invalid_trading_urls_fail_closed() {
    for trading in ["https://research.example.", "not a url", "file:///tmp/rpc"] {
        assert!(validate_endpoint("https://research.example", &[trading.into()]).is_err());
    }
    assert!(
        validate_endpoint(
            "https://RESEARCH.EXAMPLE.",
            &["https://research.example".into()]
        )
        .is_err()
    );
}

#[test]
fn rejected_observations_preserve_raw_data_with_bounded_events() {
    let now = 1_000_000;
    let mut observation = assemble(
        pool(),
        header(now - 120001),
        timed("BTCUSDT", now),
        timed("NEARUSDT", now),
        now,
    )
    .unwrap();
    assert_eq!(validate_observation(&observation), Err(Rejection::PoolAge));
    let (event, details) = observation_event(&observation, "fixture", now, now);
    assert_eq!(event, "market_rejected");
    assert_eq!(details["reason"], "pool_age");
    assert!(details.get("observation").is_some());
    observation.btc.book.bid = "1".repeat(65);
    let (_, details) = observation_event(&observation, "fixture", now, now);
    assert_eq!(details["reason"], "observation_limit");
    assert!(details.get("observation").is_none());
    assert!(details.to_string().len() < EVENT_LIMIT);
}

#[test]
fn validation_accepts_boundaries_and_matches_shared_fixture() {
    let now = 1_000_000;
    let mut observation = assemble(
        pool(),
        header(now),
        timed("BTCUSDT", now),
        timed("NEARUSDT", now),
        now,
    )
    .unwrap();
    let fixture: Value = serde_json::from_str(include_str!(
        "../../../../research/wbtc_shadow/observation_fixture.json"
    ))
    .unwrap();
    assert_eq!(
        serde_json::to_value(&observation).unwrap(),
        fixture["details"]["observation"]
    );
    observation.pool_timestamp_ms = now - 120000;
    observation.btc.requested_at_ms = now - 5000;
    observation.pool.total_fee = 9999;
    assert_eq!(validate_observation(&observation), Ok(()));
    observation.btc.requested_at_ms -= 1;
    assert_eq!(validate_observation(&observation), Err(Rejection::BookAge));
}

#[tokio::test]
async fn disabled_tick_needs_no_endpoint_or_network() {
    let mut cfg = MockConfig::default();
    cfg.wbtc_shadow_enabled = Some(false);
    assert!(!cfg.wbtc_shadow_enabled());
    assert!(
        tick(&reqwest::Client::new(), &cfg, "", &[])
            .await
            .unwrap()
            .is_none()
    );
}

#[tokio::test]
async fn enabled_tick_rejects_invalid_startup_url_without_global_config() {
    let mut cfg = MockConfig::default();
    cfg.wbtc_shadow_enabled = Some(true);
    assert!(
        tick(
            &reqwest::Client::new(),
            &cfg,
            "https://rpc.mainnet.near.org.",
            &[]
        )
        .await
        .is_err()
    );
}

#[tokio::test]
async fn http_market_roundtrip_uses_same_block_and_current_book() {
    let mut server = mockito::Server::new_async().await;
    let now = Utc::now().timestamp_millis();
    let query = server.mock("POST", "/").match_body(mockito::Matcher::PartialJson(json!({"method":"query", "params":{"args_base64":BASE64_STANDARD.encode(serde_json::to_vec(&json!({"pool_id":POOL_ID})).unwrap())}})))
        .with_body(json!({"result":{"result":serde_json::to_vec(&pool()).unwrap(),"block_hash":"block"}}).to_string()).create_async().await;
    let block = server.mock("POST", "/").match_body(mockito::Matcher::PartialJson(json!({"method":"block", "params":{"block_id":"block"}})))
        .with_body(json!({"result":{"header":{"hash":"block","timestamp_nanosec":(now*1_000_000).to_string()}}}).to_string()).create_async().await;
    for symbol in ["BTCUSDT", "NEARUSDT"] {
        server
            .mock("GET", "/api/v3/ticker/bookTicker")
            .match_query(mockito::Matcher::UrlEncoded("symbol".into(), symbol.into()))
            .with_body(json!({"symbol":symbol,"bidPrice":"10","askPrice":"11"}).to_string())
            .create_async()
            .await;
    }
    let observation = market(
        &reqwest::Client::new(),
        &server.url().parse().unwrap(),
        &server.url(),
    )
    .await
    .unwrap();
    assert_eq!(observation.pool_id, POOL_ID);
    assert_eq!(observation.block_hash, "block");
    query.assert_async().await;
    block.assert_async().await;
}

#[tokio::test]
async fn http_errors_invalid_json_and_size_limits_are_rejected() {
    let mut server = mockito::Server::new_async().await;
    let client = reqwest::Client::new();
    for (path, status, body) in [
        ("/status", 503, "{}".into()),
        ("/invalid", 200, "not-json".into()),
        ("/large", 200, "x".repeat(BODY_LIMIT + 1)),
    ] {
        server
            .mock("GET", path)
            .with_status(status)
            .with_body(body)
            .create_async()
            .await;
        assert!(
            read_json::<Value>(client.get(format!("{}{path}", server.url())))
                .await
                .is_err()
        );
    }
    server
        .mock("POST", "/error")
        .with_body("{\"error\": {\"message\": \"secret\"}}")
        .create_async()
        .await;
    let error = rpc::<Value>(
        &client,
        &format!("{}/error", server.url()).parse().unwrap(),
        "query",
        json!({}),
    )
    .await
    .unwrap_err();
    assert!(!format!("{error:#}").contains("secret"));
    server
        .mock("POST", "/missing")
        .with_body("{}")
        .create_async()
        .await;
    assert!(
        rpc::<Value>(
            &client,
            &format!("{}/missing", server.url()).parse().unwrap(),
            "query",
            json!({})
        )
        .await
        .is_err()
    );
}
