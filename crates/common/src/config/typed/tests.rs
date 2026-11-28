use super::*;
#[allow(unused_imports)]
use crate::config::ConfigAccess;
use crate::config::store::{ConfigGuard, EnvGuard};
use std::time::Duration;

use serial_test::serial;

// ── bool keys ──

#[test]
#[serial]
fn test_trade_enabled_default() {
    let _env = EnvGuard::remove("TRADE_ENABLED");
    crate::config::store::remove("TRADE_ENABLED");
    assert!(!typed().trade_enabled());
}

#[test]
#[serial]
fn test_trade_enabled_override() {
    let _guard = ConfigGuard::new("TRADE_ENABLED", "true");
    assert!(typed().trade_enabled());
}

#[test]
#[serial]
fn test_arbitrage_needed_default() {
    let _env = EnvGuard::remove("ARBITRAGE_NEEDED");
    crate::config::store::remove("ARBITRAGE_NEEDED");
    assert!(!typed().arbitrage_needed());
}

#[test]
#[serial]
fn test_trade_unwrap_on_stop_default() {
    let _env = EnvGuard::remove("TRADE_UNWRAP_ON_STOP");
    crate::config::store::remove("TRADE_UNWRAP_ON_STOP");
    assert!(!typed().trade_unwrap_on_stop());
}

// ── reverted flags (commit 3597acf): default false until follow-up PRs ──
//
// `TRADE_BIAS_CORRECTION_ENABLED` / `PORTFOLIO_PRED_ERR_DIAGONAL_ENABLED` /
// `TRADE_COST_AWARE_RETURN_ENABLED` were flipped from `default: true` back to
// `default: false` because the cost-aware / pred-err-diagonal pipeline ships
// with two known numerical limitations (Entry-from-cash exit-token under-
// pricing, Additive `k=0.1` collapsing diversification on low-volatility
// regimes). These tests pin the default to `false` so an accidental re-flip
// is caught at CI time rather than silently re-enabling the partially-shipped
// pipeline.

#[test]
#[serial]
fn test_trade_bias_correction_enabled_default_false() {
    let _env = EnvGuard::remove("TRADE_BIAS_CORRECTION_ENABLED");
    crate::config::store::remove("TRADE_BIAS_CORRECTION_ENABLED");
    assert!(
        !typed().trade_bias_correction_enabled(),
        "TRADE_BIAS_CORRECTION_ENABLED must default to false until the follow-up Δw-based cost accounting lands"
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_enabled_default_false() {
    let _env = EnvGuard::remove("PORTFOLIO_PRED_ERR_DIAGONAL_ENABLED");
    crate::config::store::remove("PORTFOLIO_PRED_ERR_DIAGONAL_ENABLED");
    assert!(
        !typed().portfolio_pred_err_diagonal_enabled(),
        "PORTFOLIO_PRED_ERR_DIAGONAL_ENABLED must default to false until correlation-preserving rescaling lands"
    );
}

#[test]
#[serial]
fn test_trade_cost_aware_return_enabled_default_false() {
    let _env = EnvGuard::remove("TRADE_COST_AWARE_RETURN_ENABLED");
    crate::config::store::remove("TRADE_COST_AWARE_RETURN_ENABLED");
    assert!(
        !typed().trade_cost_aware_return_enabled(),
        "TRADE_COST_AWARE_RETURN_ENABLED must default to false until Δw-based cost accounting lands"
    );
}

#[test]
#[serial]
fn test_trade_all_predicted_enabled_default_false() {
    let _env = EnvGuard::remove("TRADE_ALL_PREDICTED_ENABLED");
    crate::config::store::remove("TRADE_ALL_PREDICTED_ENABLED");
    assert!(
        !typed().trade_all_predicted_enabled(),
        "TRADE_ALL_PREDICTED_ENABLED must default to false so production keeps the legacy fixed-set behavior until the simulate A/B sweep validates the all-token policy"
    );
}

#[test]
#[serial]
fn test_trade_all_predicted_enabled_override_true() {
    let _guard = ConfigGuard::new("TRADE_ALL_PREDICTED_ENABLED", "true");
    assert!(typed().trade_all_predicted_enabled());
}

// ── u32 keys ──

#[test]
#[serial]
fn test_trade_initial_investment_default() {
    let _env = EnvGuard::remove("TRADE_INITIAL_INVESTMENT");
    crate::config::store::remove("TRADE_INITIAL_INVESTMENT");
    assert_eq!(typed().trade_initial_investment(), 100);
}

#[test]
#[serial]
fn test_trade_top_tokens_default() {
    let _env = EnvGuard::remove("TRADE_TOP_TOKENS");
    crate::config::store::remove("TRADE_TOP_TOKENS");
    assert_eq!(typed().trade_top_tokens(), 10);
}

#[test]
#[serial]
fn test_trade_evaluation_days_default() {
    let _env = EnvGuard::remove("TRADE_EVALUATION_DAYS");
    crate::config::store::remove("TRADE_EVALUATION_DAYS");
    assert_eq!(typed().trade_evaluation_days(), 10);
}

#[test]
#[serial]
fn test_trade_account_reserve_default() {
    let _env = EnvGuard::remove("TRADE_ACCOUNT_RESERVE");
    crate::config::store::remove("TRADE_ACCOUNT_RESERVE");
    assert_eq!(typed().trade_account_reserve(), 10);
}

#[test]
#[serial]
fn test_trade_prediction_max_retries_default() {
    let _env = EnvGuard::remove("TRADE_PREDICTION_MAX_RETRIES");
    crate::config::store::remove("TRADE_PREDICTION_MAX_RETRIES");
    assert_eq!(typed().trade_prediction_max_retries(), 2);
}

#[test]
#[serial]
fn test_trade_prediction_concurrency_default() {
    let _env = EnvGuard::remove("TRADE_PREDICTION_CONCURRENCY");
    crate::config::store::remove("TRADE_PREDICTION_CONCURRENCY");
    assert_eq!(typed().trade_prediction_concurrency(), 4);
}

#[test]
#[serial]
fn test_trade_prediction_chunk_size_default() {
    let _env = EnvGuard::remove("TRADE_PREDICTION_CHUNK_SIZE");
    crate::config::store::remove("TRADE_PREDICTION_CHUNK_SIZE");
    assert_eq!(typed().trade_prediction_chunk_size(), 20);
}

#[test]
#[serial]
fn test_trade_prediction_model_threads_default() {
    let _env = EnvGuard::remove("TRADE_PREDICTION_MODEL_THREADS");
    crate::config::store::remove("TRADE_PREDICTION_MODEL_THREADS");
    assert_eq!(typed().trade_prediction_model_threads(), 3);
}

#[test]
#[serial]
fn test_trade_min_pool_liquidity_default() {
    let _env = EnvGuard::remove("TRADE_MIN_POOL_LIQUIDITY");
    crate::config::store::remove("TRADE_MIN_POOL_LIQUIDITY");
    assert_eq!(typed().trade_min_pool_liquidity(), 100);
}

#[test]
#[serial]
fn test_trade_token_cache_concurrency_default() {
    let _env = EnvGuard::remove("TRADE_TOKEN_CACHE_CONCURRENCY");
    crate::config::store::remove("TRADE_TOKEN_CACHE_CONCURRENCY");
    assert_eq!(typed().trade_token_cache_concurrency(), 8);
}

#[test]
#[serial]
fn test_trade_min_pool_liquidity_override() {
    let _guard = ConfigGuard::new("TRADE_MIN_POOL_LIQUIDITY", "200");
    assert_eq!(typed().trade_min_pool_liquidity(), 200);
}

#[test]
#[serial]
fn test_harvest_min_amount_default() {
    let _env = EnvGuard::remove("HARVEST_MIN_AMOUNT");
    crate::config::store::remove("HARVEST_MIN_AMOUNT");
    assert_eq!(typed().harvest_min_amount(), 10);
}

#[test]
#[serial]
fn test_harvest_reserve_amount_default() {
    let _env = EnvGuard::remove("HARVEST_RESERVE_AMOUNT");
    crate::config::store::remove("HARVEST_RESERVE_AMOUNT");
    assert_eq!(typed().harvest_reserve_amount(), 1);
}

#[test]
#[serial]
fn test_pool_info_retention_days_default() {
    let _env = EnvGuard::remove("POOL_INFO_RETENTION_DAYS");
    crate::config::store::remove("POOL_INFO_RETENTION_DAYS");
    assert_eq!(typed().pool_info_retention_days(), 30);
}

#[test]
#[serial]
fn test_token_rates_retention_days_default() {
    let _env = EnvGuard::remove("TOKEN_RATES_RETENTION_DAYS");
    crate::config::store::remove("TOKEN_RATES_RETENTION_DAYS");
    assert_eq!(typed().token_rates_retention_days(), 90);
}

#[test]
#[serial]
fn test_rpc_max_attempts_default() {
    let _env = EnvGuard::remove("RPC_MAX_ATTEMPTS");
    crate::config::store::remove("RPC_MAX_ATTEMPTS");
    assert_eq!(typed().rpc_max_attempts(), 128);
}

// ── u64 keys ──

#[test]
#[serial]
fn test_trade_prediction_retry_delay_seconds_default() {
    let _env = EnvGuard::remove("TRADE_PREDICTION_RETRY_DELAY_SECONDS");
    crate::config::store::remove("TRADE_PREDICTION_RETRY_DELAY_SECONDS");
    assert_eq!(typed().trade_prediction_retry_delay_seconds(), 5);
}

#[test]
#[serial]
fn test_harvest_interval_seconds_default() {
    let _env = EnvGuard::remove("HARVEST_INTERVAL_SECONDS");
    crate::config::store::remove("HARVEST_INTERVAL_SECONDS");
    assert_eq!(typed().harvest_interval_seconds(), 86400);
}

#[test]
#[serial]
fn test_cron_max_sleep_seconds_default() {
    let _env = EnvGuard::remove("CRON_MAX_SLEEP_SECONDS");
    crate::config::store::remove("CRON_MAX_SLEEP_SECONDS");
    assert_eq!(typed().cron_max_sleep_seconds(), 60);
}

#[test]
#[serial]
fn test_ref_flow_enabled_default_false() {
    let _env = EnvGuard::remove("REF_FLOW_ENABLED");
    crate::config::store::remove("REF_FLOW_ENABLED");
    assert!(!typed().ref_flow_enabled());
}

#[test]
#[serial]
fn test_ref_flow_cron_schedule_default_is_every_30_minutes() {
    let _env = EnvGuard::remove("REF_FLOW_CRON_SCHEDULE");
    crate::config::store::remove("REF_FLOW_CRON_SCHEDULE");
    let schedule = typed().ref_flow_cron_schedule();
    assert_eq!(schedule, "0 0,30 * * * *");
    let parsed: std::result::Result<cron::Schedule, _> = schedule.parse();
    assert!(parsed.is_ok(), "default must be a valid cron expression");
}

#[test]
#[serial]
fn test_ref_flow_retention_days_default() {
    let _env = EnvGuard::remove("REF_FLOW_RETENTION_DAYS");
    crate::config::store::remove("REF_FLOW_RETENTION_DAYS");
    assert_eq!(typed().ref_flow_retention_days(), 90);
}

#[test]
#[serial]
fn test_ref_flow_day_allow_cap_default() {
    let _env = EnvGuard::remove("REF_FLOW_DAY_ALLOW_CAP");
    crate::config::store::remove("REF_FLOW_DAY_ALLOW_CAP");
    assert_eq!(typed().ref_flow_day_allow_cap(), 113_000);
}

#[test]
#[serial]
fn test_cron_log_threshold_seconds_default() {
    let _env = EnvGuard::remove("CRON_LOG_THRESHOLD_SECONDS");
    crate::config::store::remove("CRON_LOG_THRESHOLD_SECONDS");
    assert_eq!(typed().cron_log_threshold_seconds(), 300);
}

// ── u128 keys ──

#[test]
#[serial]
fn test_harvest_balance_multiplier_default() {
    let _env = EnvGuard::remove("HARVEST_BALANCE_MULTIPLIER");
    crate::config::store::remove("HARVEST_BALANCE_MULTIPLIER");
    assert_eq!(typed().harvest_balance_multiplier(), 128);
}

#[test]
#[serial]
fn test_harvest_balance_multiplier_override() {
    let _guard = ConfigGuard::new("HARVEST_BALANCE_MULTIPLIER", "256");
    assert_eq!(typed().harvest_balance_multiplier(), 256);
}

// ── f64 keys ──

#[test]
#[serial]
fn test_portfolio_rebalance_threshold_default() {
    let _env = EnvGuard::remove("PORTFOLIO_REBALANCE_THRESHOLD");
    crate::config::store::remove("PORTFOLIO_REBALANCE_THRESHOLD");
    assert!((typed().portfolio_rebalance_threshold() - 0.1).abs() < f64::EPSILON);
}

#[test]
#[serial]
fn test_liquidity_volume_weight_default() {
    let _env = EnvGuard::remove("LIQUIDITY_VOLUME_WEIGHT");
    crate::config::store::remove("LIQUIDITY_VOLUME_WEIGHT");
    assert!((typed().liquidity_volume_weight() - 0.6).abs() < f64::EPSILON);
}

#[test]
#[serial]
fn test_liquidity_pool_weight_default() {
    let _env = EnvGuard::remove("LIQUIDITY_POOL_WEIGHT");
    crate::config::store::remove("LIQUIDITY_POOL_WEIGHT");
    assert!((typed().liquidity_pool_weight() - 0.4).abs() < f64::EPSILON);
}

#[test]
#[serial]
fn test_liquidity_error_default_score_default() {
    let _env = EnvGuard::remove("LIQUIDITY_ERROR_DEFAULT_SCORE");
    crate::config::store::remove("LIQUIDITY_ERROR_DEFAULT_SCORE");
    assert!((typed().liquidity_error_default_score() - 0.3).abs() < f64::EPSILON);
}

#[test]
#[serial]
fn test_prediction_mape_excellent_default() {
    let _env = EnvGuard::remove("PREDICTION_MAPE_EXCELLENT");
    crate::config::store::remove("PREDICTION_MAPE_EXCELLENT");
    assert!((typed().prediction_mape_excellent() - 3.0).abs() < f64::EPSILON);
}

#[test]
#[serial]
fn test_prediction_mape_poor_default() {
    let _env = EnvGuard::remove("PREDICTION_MAPE_POOR");
    crate::config::store::remove("PREDICTION_MAPE_POOR");
    assert!((typed().prediction_mape_poor() - 15.0).abs() < f64::EPSILON);
}

// ── i64 keys ──

#[test]
#[serial]
fn test_prediction_record_retention_days_default() {
    let _env = EnvGuard::remove("PREDICTION_RECORD_RETENTION_DAYS");
    crate::config::store::remove("PREDICTION_RECORD_RETENTION_DAYS");
    assert_eq!(typed().prediction_record_retention_days(), 30);
}

#[test]
#[serial]
fn test_prediction_unevaluated_retention_days_default() {
    let _env = EnvGuard::remove("PREDICTION_UNEVALUATED_RETENTION_DAYS");
    crate::config::store::remove("PREDICTION_UNEVALUATED_RETENTION_DAYS");
    assert_eq!(typed().prediction_unevaluated_retention_days(), 20);
}

#[test]
#[serial]
fn test_prediction_eval_tolerance_minutes_default() {
    let _env = EnvGuard::remove("PREDICTION_EVAL_TOLERANCE_MINUTES");
    crate::config::store::remove("PREDICTION_EVAL_TOLERANCE_MINUTES");
    assert_eq!(typed().prediction_eval_tolerance_minutes(), 30);
}

#[test]
#[serial]
fn test_prediction_accuracy_window_default() {
    let _env = EnvGuard::remove("PREDICTION_ACCURACY_WINDOW");
    crate::config::store::remove("PREDICTION_ACCURACY_WINDOW");
    assert_eq!(typed().prediction_accuracy_window(), 20);
}

// ── usize keys ──

#[test]
#[serial]
fn test_prediction_accuracy_min_samples_default() {
    let _env = EnvGuard::remove("PREDICTION_ACCURACY_MIN_SAMPLES");
    crate::config::store::remove("PREDICTION_ACCURACY_MIN_SAMPLES");
    assert_eq!(typed().prediction_accuracy_min_samples(), 5);
}

// ── String keys ──

#[test]
#[serial]
fn test_trade_cron_schedule_default() {
    let _env = EnvGuard::remove("TRADE_CRON_SCHEDULE");
    crate::config::store::remove("TRADE_CRON_SCHEDULE");
    assert_eq!(typed().trade_cron_schedule(), "0 0 0 * * *");
}

#[test]
#[serial]
fn test_record_rates_cron_schedule_default() {
    let _env = EnvGuard::remove("RECORD_RATES_CRON_SCHEDULE");
    crate::config::store::remove("RECORD_RATES_CRON_SCHEDULE");
    assert_eq!(typed().record_rates_cron_schedule(), "0 */15 * * * *");
}

#[test]
#[serial]
fn test_db_maintenance_cron_schedule_default() {
    let _env = EnvGuard::remove("DB_MAINTENANCE_CRON_SCHEDULE");
    crate::config::store::remove("DB_MAINTENANCE_CRON_SCHEDULE");
    assert_eq!(typed().db_maintenance_cron_schedule(), "0 0 4 * * 7");
}

// ── Duration keys ──

#[test]
#[serial]
fn test_arbitrage_token_not_found_wait_default() {
    let _env = EnvGuard::remove("ARBITRAGE_TOKEN_NOT_FOUND_WAIT");
    crate::config::store::remove("ARBITRAGE_TOKEN_NOT_FOUND_WAIT");
    assert_eq!(
        typed().arbitrage_token_not_found_wait(),
        Duration::from_secs(1)
    );
}

#[test]
#[serial]
fn test_arbitrage_other_error_wait_default() {
    let _env = EnvGuard::remove("ARBITRAGE_OTHER_ERROR_WAIT");
    crate::config::store::remove("ARBITRAGE_OTHER_ERROR_WAIT");
    assert_eq!(typed().arbitrage_other_error_wait(), Duration::from_secs(5));
}

#[test]
#[serial]
fn test_arbitrage_preview_not_found_wait_default() {
    let _env = EnvGuard::remove("ARBITRAGE_PREVIEW_NOT_FOUND_WAIT");
    crate::config::store::remove("ARBITRAGE_PREVIEW_NOT_FOUND_WAIT");
    assert_eq!(
        typed().arbitrage_preview_not_found_wait(),
        Duration::from_secs(2)
    );
}

#[test]
#[serial]
fn test_arbitrage_duration_override() {
    let _guard = ConfigGuard::new("ARBITRAGE_OTHER_ERROR_WAIT", "10s");
    assert_eq!(
        typed().arbitrage_other_error_wait(),
        Duration::from_secs(10)
    );
}

// ── Result<String> keys ──

#[test]
#[serial]
fn test_harvest_account_id_required() {
    let _env = EnvGuard::remove("HARVEST_ACCOUNT_ID");
    crate::config::store::remove("HARVEST_ACCOUNT_ID");
    assert!(typed().harvest_account_id().is_err());
}

// ── MockConfig tests ──

#[test]
fn test_mock_config_override() {
    let mut mock = MockConfig::new();
    mock.trade_enabled = Some(true);
    mock.trade_min_pool_liquidity = Some(500);
    assert!(mock.trade_enabled());
    assert_eq!(mock.trade_min_pool_liquidity(), 500);
}

#[test]
fn test_mock_config_delegates_to_real() {
    let mock = MockConfig::new();
    // Without override, delegates to ConfigResolver
    // Just verify it doesn't panic
    let _ = mock.trade_enabled();
    let _ = mock.trade_top_tokens();
}

// ── trade_price_history_days ──

#[test]
#[serial]
fn test_trade_price_history_days_default() {
    let _env = EnvGuard::remove("TRADE_PRICE_HISTORY_DAYS");
    crate::config::store::remove("TRADE_PRICE_HISTORY_DAYS");
    assert_eq!(typed().trade_price_history_days(), 30);
}

// ── ConfigValueType tests ──

#[test]
fn test_config_value_type_as_str() {
    assert_eq!(ConfigValueType::Bool.as_str(), "bool");
    assert_eq!(ConfigValueType::U16.as_str(), "u16");
    assert_eq!(ConfigValueType::U32.as_str(), "u32");
    assert_eq!(ConfigValueType::U64.as_str(), "u64");
    assert_eq!(ConfigValueType::U128.as_str(), "u128");
    assert_eq!(ConfigValueType::I64.as_str(), "i64");
    assert_eq!(ConfigValueType::F64.as_str(), "f64");
    assert_eq!(ConfigValueType::String.as_str(), "string");
    assert_eq!(ConfigValueType::Duration.as_str(), "duration");
}

#[test]
fn test_config_value_type_display() {
    assert_eq!(format!("{}", ConfigValueType::Bool), "bool");
    assert_eq!(format!("{}", ConfigValueType::String), "string");
    assert_eq!(format!("{}", ConfigValueType::Duration), "duration");
}

// ── display_string tests ──

#[test]
fn test_display_string_bool() {
    assert_eq!(<bool as ConfigResolve>::display_string(true), "true");
    assert_eq!(<bool as ConfigResolve>::display_string(false), "false");
}

#[test]
fn test_display_string_u32() {
    assert_eq!(<u32 as ConfigResolve>::display_string(42), "42");
}

#[test]
fn test_display_string_string() {
    assert_eq!(
        <String as ConfigResolve>::display_string("hello".to_string()),
        "hello"
    );
}

#[test]
fn test_display_string_duration() {
    let d = Duration::from_secs(5);
    let s = <Duration as ConfigResolve>::display_string(d);
    assert_eq!(s, "5s");
}

#[test]
fn test_display_string_result_ok() {
    let v: anyhow::Result<String> = Ok("value".to_string());
    assert_eq!(
        <anyhow::Result<String> as ConfigResolve>::display_string(v),
        "value"
    );
}

#[test]
fn test_display_string_result_err() {
    let v: anyhow::Result<String> = Err(anyhow::anyhow!("not found"));
    assert_eq!(
        <anyhow::Result<String> as ConfigResolve>::display_string(v),
        "(未設定)"
    );
}

// ── ConfigResolve::VALUE_TYPE tests ──

#[test]
fn test_value_type_bool() {
    assert_eq!(<bool as ConfigResolve>::VALUE_TYPE, ConfigValueType::Bool);
}

#[test]
fn test_value_type_u16() {
    assert_eq!(<u16 as ConfigResolve>::VALUE_TYPE, ConfigValueType::U16);
}

#[test]
fn test_value_type_u32() {
    assert_eq!(<u32 as ConfigResolve>::VALUE_TYPE, ConfigValueType::U32);
}

#[test]
fn test_value_type_u64() {
    assert_eq!(<u64 as ConfigResolve>::VALUE_TYPE, ConfigValueType::U64);
}

#[test]
fn test_value_type_u128() {
    assert_eq!(<u128 as ConfigResolve>::VALUE_TYPE, ConfigValueType::U128);
}

#[test]
fn test_value_type_usize_maps_to_u64() {
    assert_eq!(<usize as ConfigResolve>::VALUE_TYPE, ConfigValueType::U64);
}

#[test]
fn test_value_type_i64() {
    assert_eq!(<i64 as ConfigResolve>::VALUE_TYPE, ConfigValueType::I64);
}

#[test]
fn test_value_type_f64() {
    assert_eq!(<f64 as ConfigResolve>::VALUE_TYPE, ConfigValueType::F64);
}

#[test]
fn test_value_type_string() {
    assert_eq!(
        <String as ConfigResolve>::VALUE_TYPE,
        ConfigValueType::String
    );
}

#[test]
fn test_value_type_duration() {
    assert_eq!(
        <Duration as ConfigResolve>::VALUE_TYPE,
        ConfigValueType::Duration
    );
}

#[test]
fn test_value_type_result_string() {
    assert_eq!(
        <anyhow::Result<String> as ConfigResolve>::VALUE_TYPE,
        ConfigValueType::String
    );
}

// ── KEY_DEFINITIONS tests ──

#[test]
fn test_key_definitions_count() {
    // define_typed_config! に定義されたキーの数と一致すること
    assert_eq!(KEY_DEFINITIONS.len(), 86);
}

#[test]
fn test_key_definitions_fields_non_empty() {
    for def in KEY_DEFINITIONS {
        assert!(!def.key.is_empty(), "key should not be empty");
        assert!(
            !def.description.trim().is_empty(),
            "description should not be empty for key: {}",
            def.key
        );
        assert!(
            !def.value_type.as_str().is_empty(),
            "value_type should not be empty for key: {}",
            def.key
        );
        assert!(
            !def.default_value.is_empty(),
            "default_value should not be empty for key: {}",
            def.key
        );
    }
}

#[test]
fn test_key_definitions_no_duplicate_keys() {
    let mut keys: Vec<&str> = KEY_DEFINITIONS.iter().map(|d| d.key).collect();
    let original_len = keys.len();
    keys.sort();
    keys.dedup();
    assert_eq!(
        keys.len(),
        original_len,
        "KEY_DEFINITIONS should not have duplicate keys"
    );
}

#[test]
fn test_key_definitions_trade_enabled_metadata() {
    let def = KEY_DEFINITIONS
        .iter()
        .find(|d| d.key == "TRADE_ENABLED")
        .expect("TRADE_ENABLED should exist in KEY_DEFINITIONS");
    assert_eq!(def.value_type, ConfigValueType::Bool);
    assert_eq!(def.default_value, "false");
    assert!(def.description.contains("trading"));
}

// ── resolve_all_without_db tests ──

#[test]
#[serial]
fn test_resolve_all_without_db_count() {
    let resolved = resolve_all_without_db();
    assert_eq!(resolved.len(), KEY_DEFINITIONS.len());
}

#[test]
#[serial]
fn test_resolve_all_without_db_fields_non_empty() {
    let resolved = resolve_all_without_db();
    for info in &resolved {
        assert!(!info.key.is_empty(), "key should not be empty");
        assert!(
            !info.description.is_empty(),
            "description should not be empty for key: {}",
            info.key
        );
        assert!(
            !info.value_type.as_str().is_empty(),
            "value_type should not be empty for key: {}",
            info.key
        );
        // resolved_value can be "(未設定)" for required keys
    }
}

#[test]
#[serial]
fn test_resolve_all_without_db_trade_enabled() {
    let _env = EnvGuard::remove("TRADE_ENABLED");
    crate::config::store::remove("TRADE_ENABLED");

    let resolved = resolve_all_without_db();
    let info = resolved
        .iter()
        .find(|r| r.key == "TRADE_ENABLED")
        .expect("TRADE_ENABLED should exist in resolved list");
    assert_eq!(info.value_type, ConfigValueType::Bool);
    assert_eq!(info.resolved_value, "false");
}

#[test]
#[serial]
fn test_resolve_all_without_db_excludes_db() {
    use crate::config::store::DbStoreGuard;
    use std::collections::HashMap;

    let _db_guard = DbStoreGuard::new();
    let _env = EnvGuard::remove("TRADE_ENABLED");
    crate::config::store::remove("TRADE_ENABLED");

    // DB に true をセットしても resolve_all_without_db はスキップする
    crate::config::store::load_db_config(HashMap::from([(
        "TRADE_ENABLED".to_string(),
        "true".to_string(),
    )]));

    let resolved = resolve_all_without_db();
    let info = resolved
        .iter()
        .find(|r| r.key == "TRADE_ENABLED")
        .expect("TRADE_ENABLED should exist");
    // DB の値は無視され、デフォルトの false が返る
    assert_eq!(info.resolved_value, "false");
}

#[test]
#[serial]
fn test_resolve_all_without_db_env_override() {
    // 環境変数で設定した値が resolve_all_without_db に反映されること
    let _env = EnvGuard::set("TRADE_ENABLED", "true");
    crate::config::store::remove("TRADE_ENABLED");

    let resolved = resolve_all_without_db();
    let info = resolved
        .iter()
        .find(|r| r.key == "TRADE_ENABLED")
        .expect("TRADE_ENABLED should exist");
    assert_eq!(info.resolved_value, "true");
}

#[test]
#[serial]
fn test_resolve_all_without_db_description_trimmed() {
    // description に前後の空白がないこと
    let resolved = resolve_all_without_db();
    for info in &resolved {
        assert_eq!(
            info.description,
            info.description.trim(),
            "description should be trimmed for key: {}",
            info.key
        );
    }
}

#[test]
#[serial]
fn test_resolve_all_without_db_harvest_account_id_unset() {
    let _env = EnvGuard::remove("HARVEST_ACCOUNT_ID");
    crate::config::store::remove("HARVEST_ACCOUNT_ID");

    let resolved = resolve_all_without_db();
    let info = resolved
        .iter()
        .find(|r| r.key == "HARVEST_ACCOUNT_ID")
        .expect("HARVEST_ACCOUNT_ID should exist");
    assert_eq!(info.value_type, ConfigValueType::String);
    assert_eq!(info.resolved_value, "(未設定)");
}

// ── PredErrDiagonalMode (typed enum config) ──

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_mode_default_is_additive() {
    use crate::algorithm::portfolio::PredErrDiagonalMode;

    let _env = EnvGuard::remove("PORTFOLIO_PRED_ERR_DIAGONAL_MODE");
    crate::config::store::remove("PORTFOLIO_PRED_ERR_DIAGONAL_MODE");
    assert_eq!(
        typed().portfolio_pred_err_diagonal_mode(),
        PredErrDiagonalMode::Additive,
        "F008 Phase 1: default should be Additive (correlation-preserving)"
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_mode_override_max() {
    use crate::algorithm::portfolio::PredErrDiagonalMode;

    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_MODE", "max");
    assert_eq!(
        typed().portfolio_pred_err_diagonal_mode(),
        PredErrDiagonalMode::Max
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_mode_override_additive_case_insensitive() {
    use crate::algorithm::portfolio::PredErrDiagonalMode;

    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_MODE", "ADDITIVE");
    assert_eq!(
        typed().portfolio_pred_err_diagonal_mode(),
        PredErrDiagonalMode::Additive
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_mode_typo_falls_back_to_default_in_resolve() {
    use crate::algorithm::portfolio::PredErrDiagonalMode;
    // CRITICAL-2 (cron crash loop DoS) 対策: `resolve` 経路 (cron tick 毎に
    // 呼ばれる) は typo で panic させず default fallback する。startup-only
    // パス (`resolve_without_db`) では panic を維持する非対称設計の確認。
    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_MODE", "addative");
    let v = typed().portfolio_pred_err_diagonal_mode();
    assert_eq!(v, PredErrDiagonalMode::Additive);
}

#[test]
fn test_validate_db_configs_rejects_typo_pred_err_diagonal_mode() {
    // Layer 0: 不正な enum 値が DB_STORE に流入する前に排除されることを確認。
    let mut configs = std::collections::HashMap::new();
    configs.insert(
        "PORTFOLIO_PRED_ERR_DIAGONAL_MODE".to_string(),
        "addative".to_string(),
    );
    configs.insert("PORTFOLIO_COST_ITERATIONS_MAX".to_string(), "5".to_string());

    let invalid = crate::config::validate_db_configs(&mut configs);

    assert_eq!(invalid.len(), 1);
    assert_eq!(invalid[0].0, "PORTFOLIO_PRED_ERR_DIAGONAL_MODE");
    // reason は input value を含まない (log forwarding 経由漏洩防御)。
    assert!(!invalid[0].1.contains("addative"));
    assert!(invalid[0].1.contains("additive"));
    assert!(invalid[0].1.contains("max"));

    // configs から不正値だけ remove されている。
    assert!(!configs.contains_key("PORTFOLIO_PRED_ERR_DIAGONAL_MODE"));
    assert!(configs.contains_key("PORTFOLIO_COST_ITERATIONS_MAX"));
}

/// 網羅性テスト: 既知の enum 型 typed config キーは全て validate_db_configs で
/// 検証されること。
///
/// 検出原理: 各 enum キーに対して **そのキーの enum で絶対に成立しない値**
/// (token が `__definitely_invalid__`) を流し込み、`invalid` リストに含まれる
/// ことを確認する。新規 enum 型 config を追加した場合は本リストにも追加し、
/// `validate_db_configs` への登録を強制する。
///
/// 軽量代替: 完全なマクロベースの自動登録 (architecture S2) は中規模リファクタ
/// のため follow-up とし、本 PR では「キーを追加し忘れたら CI で気づける」
/// 最低限のリストとして機能させる。
const KNOWN_ENUM_CONFIG_KEYS: &[&str] = &[
    // 新規 enum 型 typed config を追加したら本リストに追加し、
    // validate_db_configs にも検証ロジックを追加すること。
    "PORTFOLIO_PRED_ERR_DIAGONAL_MODE",
];

#[test]
fn test_validate_db_configs_handles_all_known_enum_keys() {
    for key in KNOWN_ENUM_CONFIG_KEYS {
        let mut configs = std::collections::HashMap::new();
        configs.insert(key.to_string(), "__definitely_invalid__".to_string());
        let invalid = crate::config::validate_db_configs(&mut configs);
        assert!(
            invalid.iter().any(|(k, _)| k == key),
            "validate_db_configs missed enum key {key}; \
             register validation in `validate_db_configs` (typed.rs)"
        );
        assert!(
            !configs.contains_key(*key),
            "invalid value for {key} must be removed from configs"
        );
    }
}

#[test]
fn test_validate_db_configs_reason_redacts_attacker_controlled_value() {
    // Property: 各既知 enum 型 typed config に対して攻撃者制御 canary 値を
    // 流し込んだとき、`validate_db_configs` が返す reason 文字列に canary
    // 値そのものが含まれてはならない (log forwarding 経由漏洩防御)。
    //
    // 現状 `PredErrDiagonalMode::validate_string` は固定文字列のみを返すため
    // 安全だが、新規 enum 型 typed config を追加する開発者が
    // `format!("invalid: {}", s)` のようなナイーブ実装を書いた場合に
    // CI で検出するためのカナリアテスト。
    //
    // canary は以下を満たす:
    //   - 期待バリアント名 ("additive" / "max" 等) と部分一致しない
    //   - reason 中に出現する一般的な英単語 ("expected", "one of") と一致しない
    //   - 視認しやすい unique sentinel
    const PROBE: &str = "__attacker_controlled_canary_42__";
    for key in KNOWN_ENUM_CONFIG_KEYS {
        let mut configs = std::collections::HashMap::new();
        configs.insert(key.to_string(), PROBE.to_string());
        let invalid = crate::config::validate_db_configs(&mut configs);
        let entry = invalid
            .iter()
            .find(|(k, _)| k == key)
            .unwrap_or_else(|| panic!("validate_db_configs must reject {key} = {PROBE}"));
        assert!(
            !entry.1.contains(PROBE),
            "reason for {key} leaked attacker-controlled value `{PROBE}`: {}",
            entry.1
        );
    }
}

#[test]
fn test_validate_db_configs_accepts_valid_pred_err_diagonal_mode() {
    let mut configs = std::collections::HashMap::new();
    configs.insert(
        "PORTFOLIO_PRED_ERR_DIAGONAL_MODE".to_string(),
        "max".to_string(),
    );

    let invalid = crate::config::validate_db_configs(&mut configs);

    assert!(invalid.is_empty());
    assert_eq!(
        configs
            .get("PORTFOLIO_PRED_ERR_DIAGONAL_MODE")
            .map(|s| s.as_str()),
        Some("max")
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_default_is_point_one() {
    let _env = EnvGuard::remove("PORTFOLIO_PRED_ERR_DIAGONAL_K");
    crate::config::store::remove("PORTFOLIO_PRED_ERR_DIAGONAL_K");
    assert_eq!(typed().portfolio_pred_err_diagonal_k(), 0.1);
}

// ── F016: defense-in-depth clamps ──

#[test]
#[serial]
fn test_portfolio_cost_iterations_max_default_is_within_bounds() {
    let _env = EnvGuard::remove("PORTFOLIO_COST_ITERATIONS_MAX");
    crate::config::store::remove("PORTFOLIO_COST_ITERATIONS_MAX");
    let v = typed().portfolio_cost_iterations_max();
    assert!(
        (PORTFOLIO_COST_ITERATIONS_MAX_LOWER..=PORTFOLIO_COST_ITERATIONS_MAX_UPPER).contains(&v),
        "default {v} should already lie within [{}, {}]",
        PORTFOLIO_COST_ITERATIONS_MAX_LOWER,
        PORTFOLIO_COST_ITERATIONS_MAX_UPPER,
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iterations_max_clamped_above_upper() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATIONS_MAX", "4294967295"); // u32::MAX
    assert_eq!(
        typed().portfolio_cost_iterations_max(),
        PORTFOLIO_COST_ITERATIONS_MAX_UPPER,
        "u32::MAX must be clamped to the upper bound to prevent DoS"
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iterations_max_clamped_below_lower() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATIONS_MAX", "0");
    assert_eq!(
        typed().portfolio_cost_iterations_max(),
        PORTFOLIO_COST_ITERATIONS_MAX_LOWER,
        "0 must be clamped to the lower bound so optimization runs at least once"
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iterations_max_passthrough_in_range() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATIONS_MAX", "5");
    assert_eq!(typed().portfolio_cost_iterations_max(), 5);
}

#[test]
#[serial]
fn test_trade_max_price_impact_default() {
    let _env = EnvGuard::remove("TRADE_MAX_PRICE_IMPACT");
    crate::config::store::remove("TRADE_MAX_PRICE_IMPACT");
    assert_eq!(typed().trade_max_price_impact(), 0.5);
}

#[test]
#[serial]
fn test_trade_max_price_impact_clamped_above_upper() {
    let _guard = ConfigGuard::new("TRADE_MAX_PRICE_IMPACT", "1.5");
    assert_eq!(
        typed().trade_max_price_impact(),
        TRADE_MAX_PRICE_IMPACT_UPPER
    );
}

#[test]
#[serial]
fn test_trade_max_price_impact_clamped_below_lower() {
    let _guard = ConfigGuard::new("TRADE_MAX_PRICE_IMPACT", "0.0");
    assert_eq!(
        typed().trade_max_price_impact(),
        TRADE_MAX_PRICE_IMPACT_LOWER
    );
}

#[test]
#[serial]
fn test_trade_max_price_impact_maps_nan_to_fallback() {
    let _guard = ConfigGuard::new("TRADE_MAX_PRICE_IMPACT", "NaN");
    assert_eq!(
        typed().trade_max_price_impact(),
        TRADE_MAX_PRICE_IMPACT_NAN_FALLBACK,
    );
}

#[test]
#[serial]
fn test_trade_lst_carry_enabled_default() {
    let _env = EnvGuard::remove("TRADE_LST_CARRY_ENABLED");
    crate::config::store::remove("TRADE_LST_CARRY_ENABLED");
    assert!(!typed().trade_lst_carry_enabled());
}

#[test]
#[serial]
fn test_wbtc_shadow_defaults_and_runtime_override() {
    let _enabled_env = EnvGuard::remove("WBTC_SHADOW_ENABLED");
    let _url_env = EnvGuard::remove("WBTC_SHADOW_RPC_URL");
    crate::config::store::remove("WBTC_SHADOW_ENABLED");
    crate::config::store::remove("WBTC_SHADOW_RPC_URL");
    assert!(!typed().wbtc_shadow_enabled());
    assert!(typed().wbtc_shadow_rpc_url().is_empty());
    {
        let _enabled = ConfigGuard::new("WBTC_SHADOW_ENABLED", "true");
        let _url = ConfigGuard::new("WBTC_SHADOW_RPC_URL", "https://research.example");
        assert!(typed().wbtc_shadow_enabled());
        assert_eq!(typed().wbtc_shadow_rpc_url(), "https://research.example");
    }
    assert!(!typed().wbtc_shadow_enabled());
}

#[test]
#[serial]
fn test_trade_lst_carry_min_hold_days_default_is_within_bounds() {
    let _env = EnvGuard::remove("TRADE_LST_CARRY_MIN_HOLD_DAYS");
    crate::config::store::remove("TRADE_LST_CARRY_MIN_HOLD_DAYS");
    let v = typed().trade_lst_carry_min_hold_days();
    assert!(
        (TRADE_LST_CARRY_MIN_HOLD_DAYS_LOWER..=TRADE_LST_CARRY_MIN_HOLD_DAYS_UPPER).contains(&v),
        "default {v} should already lie within [{}, {}]",
        TRADE_LST_CARRY_MIN_HOLD_DAYS_LOWER,
        TRADE_LST_CARRY_MIN_HOLD_DAYS_UPPER,
    );
}

#[test]
#[serial]
fn test_trade_lst_carry_min_hold_days_clamped_below_lower() {
    let _guard = ConfigGuard::new("TRADE_LST_CARRY_MIN_HOLD_DAYS", "7");
    assert_eq!(
        typed().trade_lst_carry_min_hold_days(),
        TRADE_LST_CARRY_MIN_HOLD_DAYS_LOWER,
        "below-floor holds must clamp up to preserve the positive-return guarantee"
    );
}

#[test]
#[serial]
fn test_trade_lst_carry_min_hold_days_clamped_above_upper() {
    let _guard = ConfigGuard::new("TRADE_LST_CARRY_MIN_HOLD_DAYS", "4294967295"); // u32::MAX
    assert_eq!(
        typed().trade_lst_carry_min_hold_days(),
        TRADE_LST_CARRY_MIN_HOLD_DAYS_UPPER,
    );
}

#[test]
#[serial]
fn test_trade_lst_carry_max_depeg_default() {
    let _env = EnvGuard::remove("TRADE_LST_CARRY_MAX_DEPEG");
    crate::config::store::remove("TRADE_LST_CARRY_MAX_DEPEG");
    assert_eq!(typed().trade_lst_carry_max_depeg(), 0.05);
}

#[test]
#[serial]
fn test_trade_lst_carry_max_depeg_clamped_above_upper() {
    let _guard = ConfigGuard::new("TRADE_LST_CARRY_MAX_DEPEG", "0.9");
    assert_eq!(
        typed().trade_lst_carry_max_depeg(),
        TRADE_LST_CARRY_MAX_DEPEG_UPPER,
    );
}

#[test]
#[serial]
fn test_trade_lst_carry_max_depeg_clamped_below_lower() {
    let _guard = ConfigGuard::new("TRADE_LST_CARRY_MAX_DEPEG", "0.0");
    assert_eq!(
        typed().trade_lst_carry_max_depeg(),
        TRADE_LST_CARRY_MAX_DEPEG_LOWER,
    );
}

#[test]
#[serial]
fn test_trade_lst_carry_max_depeg_maps_nan_to_fallback() {
    let _guard = ConfigGuard::new("TRADE_LST_CARRY_MAX_DEPEG", "NaN");
    assert_eq!(
        typed().trade_lst_carry_max_depeg(),
        TRADE_LST_CARRY_MAX_DEPEG_NAN_FALLBACK,
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_clamped_above_upper() {
    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_K", "1000.0");
    assert_eq!(
        typed().portfolio_pred_err_diagonal_k(),
        PORTFOLIO_PRED_ERR_DIAGONAL_K_UPPER,
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_clamped_below_lower() {
    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_K", "-1.0");
    assert_eq!(
        typed().portfolio_pred_err_diagonal_k(),
        PORTFOLIO_PRED_ERR_DIAGONAL_K_LOWER,
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_clamps_infinity_to_upper() {
    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_K", "inf");
    assert_eq!(
        typed().portfolio_pred_err_diagonal_k(),
        PORTFOLIO_PRED_ERR_DIAGONAL_K_UPPER,
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_clamps_neg_infinity_to_lower() {
    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_K", "-inf");
    assert_eq!(
        typed().portfolio_pred_err_diagonal_k(),
        PORTFOLIO_PRED_ERR_DIAGONAL_K_LOWER,
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_maps_nan_to_lower() {
    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_K", "NaN");
    let v = typed().portfolio_pred_err_diagonal_k();
    assert_eq!(
        v, PORTFOLIO_PRED_ERR_DIAGONAL_K_LOWER,
        "NaN must map to the lower bound (0.0) instead of poisoning the optimizer"
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_passthrough_in_range() {
    let _guard = ConfigGuard::new("PORTFOLIO_PRED_ERR_DIAGONAL_K", "0.5");
    let v = typed().portfolio_pred_err_diagonal_k();
    assert!((v - 0.5).abs() < f64::EPSILON);
}

#[test]
#[serial]
fn test_portfolio_cost_iterations_max_mock_override_is_clamped() {
    // MockConfig should also apply the clamp on the override path so that
    // the typed-config invariant holds regardless of which ConfigAccess
    // implementation a test uses.
    let mut mock = MockConfig::new();
    mock.portfolio_cost_iterations_max = Some(u32::MAX);
    assert_eq!(
        mock.portfolio_cost_iterations_max(),
        PORTFOLIO_COST_ITERATIONS_MAX_UPPER,
    );
}

#[test]
#[serial]
fn test_portfolio_pred_err_diagonal_k_mock_override_is_clamped() {
    let mut mock = MockConfig::new();
    mock.portfolio_pred_err_diagonal_k = Some(f64::NAN);
    assert_eq!(
        mock.portfolio_pred_err_diagonal_k(),
        PORTFOLIO_PRED_ERR_DIAGONAL_K_LOWER,
    );
}

#[test]
fn test_clamp_portfolio_cost_iterations_max_is_idempotent() {
    let once = clamp_portfolio_cost_iterations_max(u32::MAX);
    let twice = clamp_portfolio_cost_iterations_max(once);
    assert_eq!(once, twice);
}

#[test]
fn test_clamp_portfolio_pred_err_diagonal_k_is_idempotent() {
    let once = clamp_portfolio_pred_err_diagonal_k(1e9);
    let twice = clamp_portfolio_pred_err_diagonal_k(once);
    assert_eq!(once, twice);
    let nan_once = clamp_portfolio_pred_err_diagonal_k(f64::NAN);
    let nan_twice = clamp_portfolio_pred_err_diagonal_k(nan_once);
    assert_eq!(nan_once, nan_twice);
}

// ── F003: portfolio_cost_iteration_damping clamp ──

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_default_is_within_bounds() {
    let _env = EnvGuard::remove("PORTFOLIO_COST_ITERATION_DAMPING");
    crate::config::store::remove("PORTFOLIO_COST_ITERATION_DAMPING");
    let v = typed().portfolio_cost_iteration_damping();
    assert!(
        (PORTFOLIO_COST_ITERATION_DAMPING_LOWER..=PORTFOLIO_COST_ITERATION_DAMPING_UPPER)
            .contains(&v),
        "default {v} should already lie within [{}, {}]",
        PORTFOLIO_COST_ITERATION_DAMPING_LOWER,
        PORTFOLIO_COST_ITERATION_DAMPING_UPPER,
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_clamped_above_upper() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATION_DAMPING", "10.0");
    assert_eq!(
        typed().portfolio_cost_iteration_damping(),
        PORTFOLIO_COST_ITERATION_DAMPING_UPPER,
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_clamped_below_lower() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATION_DAMPING", "-1.0");
    assert_eq!(
        typed().portfolio_cost_iteration_damping(),
        PORTFOLIO_COST_ITERATION_DAMPING_LOWER,
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_clamps_infinity_to_upper() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATION_DAMPING", "inf");
    assert_eq!(
        typed().portfolio_cost_iteration_damping(),
        PORTFOLIO_COST_ITERATION_DAMPING_UPPER,
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_clamps_neg_infinity_to_lower() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATION_DAMPING", "-inf");
    assert_eq!(
        typed().portfolio_cost_iteration_damping(),
        PORTFOLIO_COST_ITERATION_DAMPING_LOWER,
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_maps_nan_to_fallback() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATION_DAMPING", "NaN");
    let v = typed().portfolio_cost_iteration_damping();
    assert_eq!(
        v, PORTFOLIO_COST_ITERATION_DAMPING_NAN_FALLBACK,
        "NaN must map to the fallback (0.5) instead of poisoning damp_and_diff"
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_passthrough_in_range() {
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATION_DAMPING", "0.25");
    let v = typed().portfolio_cost_iteration_damping();
    assert!((v - 0.25).abs() < f64::EPSILON);
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_zero_clamped_to_lower() {
    // Defense-in-depth: damping=0.0 freezes damp_and_diff (next = 1·prev + 0·candidate)
    // and run_cost_aware_optimization breaks at iter 1 via max_diff < CONVERGENCE_TOLERANCE,
    // silently disabling cost-aware return. The lower bound is 0.1 to block this.
    let _guard = ConfigGuard::new("PORTFOLIO_COST_ITERATION_DAMPING", "0.0");
    let v = typed().portfolio_cost_iteration_damping();
    assert_eq!(
        v, PORTFOLIO_COST_ITERATION_DAMPING_LOWER,
        "damping=0.0 must be clamped up to LOWER (={PORTFOLIO_COST_ITERATION_DAMPING_LOWER}) to prevent silent cost-aware no-op"
    );
}

#[test]
#[serial]
fn test_portfolio_cost_iteration_damping_mock_override_is_clamped() {
    let mut mock = MockConfig::new();
    mock.portfolio_cost_iteration_damping = Some(f64::NAN);
    assert_eq!(
        mock.portfolio_cost_iteration_damping(),
        PORTFOLIO_COST_ITERATION_DAMPING_NAN_FALLBACK,
    );

    let mut mock = MockConfig::new();
    mock.portfolio_cost_iteration_damping = Some(2.0);
    assert_eq!(
        mock.portfolio_cost_iteration_damping(),
        PORTFOLIO_COST_ITERATION_DAMPING_UPPER,
    );
}

#[test]
fn test_clamp_portfolio_cost_iteration_damping_is_idempotent() {
    let once = clamp_portfolio_cost_iteration_damping(2.0);
    let twice = clamp_portfolio_cost_iteration_damping(once);
    assert_eq!(once, twice);
    let nan_once = clamp_portfolio_cost_iteration_damping(f64::NAN);
    let nan_twice = clamp_portfolio_cost_iteration_damping(nan_once);
    assert_eq!(nan_once, nan_twice);
}

// ── F004: prediction_accuracy_min_samples clamp ──

#[test]
#[serial]
fn test_prediction_accuracy_min_samples_default_is_above_lower() {
    let _env = EnvGuard::remove("PREDICTION_ACCURACY_MIN_SAMPLES");
    crate::config::store::remove("PREDICTION_ACCURACY_MIN_SAMPLES");
    let v = typed().prediction_accuracy_min_samples();
    assert!(
        v >= PREDICTION_ACCURACY_MIN_SAMPLES_LOWER,
        "default {v} must be >= {PREDICTION_ACCURACY_MIN_SAMPLES_LOWER}"
    );
}

#[test]
#[serial]
fn test_prediction_accuracy_min_samples_zero_clamped_to_lower() {
    let _guard = ConfigGuard::new("PREDICTION_ACCURACY_MIN_SAMPLES", "0");
    assert_eq!(
        typed().prediction_accuracy_min_samples(),
        PREDICTION_ACCURACY_MIN_SAMPLES_LOWER,
    );
}

#[test]
#[serial]
fn test_prediction_accuracy_min_samples_passthrough_above_lower() {
    let _guard = ConfigGuard::new("PREDICTION_ACCURACY_MIN_SAMPLES", "7");
    assert_eq!(typed().prediction_accuracy_min_samples(), 7);
}

#[test]
fn test_prediction_accuracy_min_samples_mock_override_is_clamped() {
    let mut mock = MockConfig::new();
    mock.prediction_accuracy_min_samples = Some(0);
    assert_eq!(
        mock.prediction_accuracy_min_samples(),
        PREDICTION_ACCURACY_MIN_SAMPLES_LOWER,
    );

    let mut mock = MockConfig::new();
    mock.prediction_accuracy_min_samples = Some(12);
    assert_eq!(mock.prediction_accuracy_min_samples(), 12);
}

#[test]
fn test_clamp_min_samples_is_idempotent() {
    for v in [0usize, 1, 5, 1000] {
        let once = clamp_min_samples(v);
        let twice = clamp_min_samples(once);
        assert_eq!(
            once, twice,
            "clamp_min_samples must be idempotent (input={v})"
        );
        assert!(once >= PREDICTION_ACCURACY_MIN_SAMPLES_LOWER);
    }
}
