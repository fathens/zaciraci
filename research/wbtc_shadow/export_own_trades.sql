BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
WITH margin AS (
    -- Receipt-delay guard in ms. Keep equal to RECEIPT_MARGIN_MS in
    -- analyze_wbtc_shadow.py; a test compares the two.
    SELECT 600000::bigint AS receipt_margin_ms
), bounds AS (
    SELECT :'sender'::text AS sender,
           :'from_ms'::bigint AS from_ms,
           :'until_ms'::bigint AS until_ms,
           :'from_ms'::bigint - margin.receipt_margin_ms AS completeness_from_ms,
           margin.receipt_margin_ms
    FROM margin
), enrichment AS (
    SELECT count(*) FILTER (WHERE transactions.enriched_at IS NULL) AS pending_enrichment_count,
           -- Keep aligned with ref_flow::collector::MAX_ENRICH_ATTEMPTS (3).
           count(*) FILTER (WHERE attempts >= 3 AND trade_count = 0) AS isolated_count,
           count(*) FILTER (WHERE enriched_at IS NULL OR (trade_count = 0 AND attempts > 0))
               AS uncertain_enrichment_count
    FROM ref_flow_txs AS transactions, bounds
    WHERE transactions.block_time >= to_timestamp(bounds.completeness_from_ms / 1000.0) AT TIME ZONE 'UTC'
      AND transactions.block_time <= to_timestamp(bounds.until_ms / 1000.0) AT TIME ZONE 'UTC'
)
SELECT jsonb_build_object(
    'sender', bounds.sender,
    'requested_from_ms', bounds.from_ms,
    'requested_until_ms', bounds.until_ms,
    'completeness_from_ms', bounds.completeness_from_ms,
    'receipt_margin_ms', bounds.receipt_margin_ms,
    'pending_enrichment_count', enrichment.pending_enrichment_count,
    'isolated_count', enrichment.isolated_count,
    'uncertain_enrichment_count', enrichment.uncertain_enrichment_count,
    'covered_from_ms', CASE WHEN enrichment.uncertain_enrichment_count = 0 THEN bounds.from_ms END,
    'covered_until_ms', CASE WHEN enrichment.uncertain_enrichment_count = 0 THEN bounds.until_ms END,
    'trades', COALESCE((
        SELECT jsonb_agg(
            jsonb_build_object(
                'sender', trades.sender,
                'timestamp_ms', floor(extract(epoch FROM trades.block_time) * 1000)::bigint,
                'pools', to_jsonb(trades.pool_ids)
            ) ORDER BY trades.block_time, trades.receipt_id
        )
        FROM ref_flow_trades AS trades
        WHERE trades.sender = bounds.sender
          AND (974 = ANY(trades.pool_ids)
               OR array_position(trades.pool_ids, NULL) IS NOT NULL)
          AND trades.block_time >= to_timestamp(bounds.from_ms / 1000.0) AT TIME ZONE 'UTC'
          AND trades.block_time <= to_timestamp(bounds.until_ms / 1000.0) AT TIME ZONE 'UTC'
    ), '[]'::jsonb)
)
FROM bounds, enrichment;
ROLLBACK;
