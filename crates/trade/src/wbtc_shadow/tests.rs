use super::*;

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
    let observation = assemble(
        pool(),
        header(now),
        timed("BTCUSDT", now),
        timed("NEARUSDT", now),
        now,
    )
    .unwrap();
    assert_eq!(validate_observation(&observation), Ok(()));
    let raw = serde_json::to_value(observation).unwrap();
    assert_eq!(raw["near_index"], 1);
    assert_eq!(raw["pool"]["amounts"][1], "1000000000000000000000000000");
    assert!(raw.get("fair").is_none());
    let mut reversed = pool();
    reversed.token_account_ids.reverse();
    reversed.amounts.reverse();
    assert_eq!(
        assemble(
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
    type Case = (&'static str, fn(&mut Observation), Rejection);
    let cases: &[Case] = &[
        (
            "kind",
            |obs| obs.pool.pool_kind = "STABLE_SWAP".into(),
            Rejection::PoolConfiguration,
        ),
        (
            "amounts",
            |obs| {
                obs.pool.amounts.pop();
            },
            Rejection::PoolConfiguration,
        ),
        (
            "fee",
            |obs| obs.pool.total_fee = dex::FEE_DIVISOR,
            Rejection::PoolConfiguration,
        ),
        (
            "tokens",
            |obs| obs.near_index = None,
            Rejection::PoolConfiguration,
        ),
        (
            "reserve",
            |obs| obs.pool.amounts[0].0 = 0,
            Rejection::EmptyReserve,
        ),
        (
            "old pool",
            |obs| obs.pool_timestamp_ms -= 120001,
            Rejection::PoolAge,
        ),
        (
            "future pool",
            |obs| obs.pool_timestamp_ms += 1,
            Rejection::PoolAge,
        ),
        (
            "symbol",
            |obs| obs.btc.book.symbol = "OTHER".into(),
            Rejection::BookSymbol,
        ),
        (
            "nan",
            |obs| obs.btc.book.bid = "NaN".into(),
            Rejection::BookPrice,
        ),
        (
            "crossed",
            |obs| obs.btc.book.ask = "9".into(),
            Rejection::BookPrice,
        ),
        (
            "zero",
            |obs| obs.btc.book.bid = "0".into(),
            Rejection::BookPrice,
        ),
        (
            "non-numeric",
            |obs| obs.btc.book.bid = "invalid".into(),
            Rejection::BookPrice,
        ),
        (
            "future book",
            |obs| obs.btc.received_at_ms += 1,
            Rejection::BookAge,
        ),
        (
            "slow book",
            |obs| obs.btc.requested_at_ms -= 5000,
            Rejection::BookAge,
        ),
        (
            "old book",
            |obs| {
                obs.btc.received_at_ms -= 5001;
                obs.btc.requested_at_ms -= 5001;
            },
            Rejection::BookAge,
        ),
    ];
    let now = 1_000_000;
    for &(name, mutate, expected) in cases {
        let mut observation = assemble(
            pool(),
            header(now),
            timed("BTCUSDT", now),
            timed("NEARUSDT", now),
            now,
        )
        .unwrap();
        mutate(&mut observation);
        assert_eq!(validate_observation(&observation), Err(expected), "{name}");
    }
    for index in [0, 1] {
        let mut invalid = pool();
        invalid.token_account_ids[index] = "wrong.near".parse().unwrap();
        let observation = assemble(
            invalid,
            header(now),
            timed("BTCUSDT", now),
            timed("NEARUSDT", now),
            now,
        )
        .unwrap();
        assert_eq!(
            validate_observation(&observation),
            Err(Rejection::PoolConfiguration)
        );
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
        "https://./",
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
    let fixture: Value = serde_json::from_str(include_str!(
        "../../../../research/wbtc_shadow/rejected_fixture.json"
    ))
    .unwrap();
    assert_eq!(event, fixture["event"]);
    assert_eq!(details, fixture["details"]);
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
    let (event, details) = observation_event(&observation, "fixture", now, now);
    assert_eq!(event, fixture["event"]);
    assert_eq!(details, fixture["details"]);
    observation.pool_timestamp_ms = now - 120000;
    observation.btc.requested_at_ms = now - 5000;
    observation.pool.total_fee = 9999;
    assert_eq!(validate_observation(&observation), Ok(()));
    observation.btc.requested_at_ms -= 1;
    assert_eq!(validate_observation(&observation), Err(Rejection::BookAge));
}

#[test]
fn collection_events_only_mark_initial_state_and_changes() {
    let fixture: Value = serde_json::from_str(include_str!(
        "../../../../research/wbtc_shadow/collection_fixture.json"
    ))
    .unwrap();
    assert_eq!(collection_details("fixture", 1_000_000), fixture["details"]);
    let mut previous = None;
    assert_eq!(
        collection_transition(&mut previous, false).unwrap(),
        fixture["event"]
    );
    previous = None;
    assert_eq!(
        collection_transition(&mut previous, false),
        Some("collection_disabled")
    );
    assert_eq!(collection_transition(&mut previous, false), None);
    assert_eq!(
        collection_transition(&mut previous, true),
        Some("collection_enabled")
    );
    assert_eq!(collection_transition(&mut previous, true), None);
    assert_eq!(
        collection_transition(&mut previous, false),
        Some("collection_disabled")
    );
}

#[test]
fn testnet_skips_worker_without_runtime_or_network() {
    // Outside a Tokio runtime, an accidental spawn would panic.
    start_on_network(ConfigResolver, false);
}

#[test]
fn recovery_events_match_shared_fixtures() {
    let enabled: Value = serde_json::from_str(include_str!(
        "../../../../research/wbtc_shadow/enabled_fixture.json"
    ))
    .unwrap();
    let mut previous = Some(false);
    assert_eq!(
        collection_transition(&mut previous, true).unwrap(),
        enabled["event"]
    );
    assert_eq!(collection_details("fixture", 1_060_100), enabled["details"]);
    let unavailable: Value = serde_json::from_str(include_str!(
        "../../../../research/wbtc_shadow/unavailable_fixture.json"
    ))
    .unwrap();
    let (event, details) = unavailable_event(
        "fixture",
        1_060_000,
        1_060_100,
        &anyhow::anyhow!("Market request timed out"),
    );
    assert_eq!(event, unavailable["event"]);
    assert_eq!(details, unavailable["details"]);
}

#[tokio::test]
async fn cached_invalid_endpoint_does_not_send_requests() {
    let mut server = mockito::Server::new_async().await;
    let probe = server
        .mock("GET", mockito::Matcher::Any)
        .expect(0)
        .create_async()
        .await;
    let endpoint = validate_endpoint("https://rpc.mainnet.near.org.", &[])
        .map_err(|error| bounded_error(&error));
    let error = tick(&reqwest::Client::new(), &endpoint, &server.url())
        .await
        .err()
        .expect("invalid endpoint must fail before a request");
    probe.assert_async().await;
    let message = format!("{error:#}");
    assert!(message.contains("Shared public NEAR RPC"));
    assert!(!message.contains("rpc.mainnet"));
    assert!(!message.contains("https://"));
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
    let observation = tick(
        &reqwest::Client::new(),
        &Ok(server.url().parse().unwrap()),
        &server.url(),
    )
    .await
    .unwrap();
    assert_eq!(observation.pool_id, POOL_ID);
    assert_eq!(observation.block_hash, "block");
    query.assert_async().await;
    block.assert_async().await;
}

#[test]
fn event_field_and_total_limits_cover_boundaries() {
    assert!(within_field_limits(&json!("x".repeat(64))));
    assert!(!within_field_limits(&json!("x".repeat(65))));
    assert!(within_field_limits(&json!(vec![0; 8])));
    assert!(!within_field_limits(&json!(vec![0; 9])));
    let object: serde_json::Map<String, Value> =
        (0..33).map(|index| (index.to_string(), json!(0))).collect();
    assert!(!within_field_limits(&Value::Object(object)));
    let large = json!(vec![vec!["x".repeat(64); 8]; 8]);
    let larger = json!([large.clone(), large]);
    assert!(within_field_limits(&larger));
    assert!(!within_event_limits(&larger));
    let now = 1_000_000;
    let mut observation = assemble(
        pool(),
        header(now),
        timed(BTC_SYMBOL, now),
        timed(NEAR_SYMBOL, now),
        now,
    )
    .unwrap();
    observation
        .pool
        .amounts
        .iter_mut()
        .for_each(|amount| amount.0 = u128::MAX);
    observation.block_hash = "x".repeat(44);
    observation.near.book.ask = observation.near.book.bid.clone();
    assert_eq!(validate_observation(&observation), Ok(()));
    assert!(within_event_limits(
        &serde_json::to_value(&observation).unwrap()
    ));
    observation.near.book.symbol = "OTHER".into();
    assert_eq!(
        validate_observation(&observation),
        Err(Rejection::BookSymbol)
    );
    observation.near.book.symbol = NEAR_SYMBOL.into();
    observation.near.book.ask = "NaN".into();
    assert_eq!(
        validate_observation(&observation),
        Err(Rejection::BookPrice)
    );
    observation.near.book.ask = "11".into();
    observation.near.requested_at_ms -= 5000;
    assert_eq!(validate_observation(&observation), Err(Rejection::BookAge));
}

#[tokio::test]
async fn chunked_response_limit_is_enforced() {
    let mut server = mockito::Server::new_async().await;
    server
        .mock("GET", "/chunked")
        .with_chunked_body(|writer| {
            writer.write_all(&vec![b'x'; BODY_LIMIT])?;
            writer.write_all(b"x")
        })
        .create_async()
        .await;
    let error = read_json::<Value>(reqwest::Client::new().get(format!("{}/chunked", server.url())))
        .await
        .unwrap_err();
    assert!(format!("{error:#}").contains("HTTP body too large"));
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
