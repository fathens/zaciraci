-- Reconcile the bot's own recorded transactions with ref_flow ingestion.
-- Read-only. Reports counts and at most 50 public transaction hashes.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
WITH bounds AS (
    SELECT :'from_ms'::bigint AS from_ms,
           :'until_ms'::bigint AS until_ms
), recorded AS (
    -- tx_id is the Debug form `Tx(account=<account>, hash=<base58 hash>)`.
    SELECT substring(transactions.tx_id FROM '^Tx\(account=([^,() ]+), hash=[1-9A-HJ-NP-Za-km-z]{32,64}\)$')
               AS account,
           substring(transactions.tx_id FROM '^Tx\(account=[^,() ]+, hash=([1-9A-HJ-NP-Za-km-z]{32,64})\)$')
               AS tx_hash
    FROM trade_transactions AS transactions, bounds
    WHERE transactions.timestamp >= to_timestamp(bounds.from_ms / 1000.0) AT TIME ZONE 'UTC'
      AND transactions.timestamp <= to_timestamp(bounds.until_ms / 1000.0) AT TIME ZONE 'UTC'
), checked AS (
    SELECT recorded.account,
           recorded.tx_hash,
           recorded.tx_hash IS NULL AS unparsed,
           frames.tx_hash IS NULL AS missing_frame,
           frames.tx_hash IS NOT NULL AND frames.enriched_at IS NULL AS not_enriched,
           frames.enriched_at IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM ref_flow_trades AS trades
               WHERE trades.tx_hash = recorded.tx_hash
           ) AS without_trade,
           EXISTS (
               SELECT 1 FROM ref_flow_trades AS trades
               WHERE trades.tx_hash = recorded.tx_hash
           ) AND NOT EXISTS (
               SELECT 1 FROM ref_flow_trades AS trades
               WHERE trades.tx_hash = recorded.tx_hash AND trades.sender = recorded.account
           ) AS sender_mismatch
    FROM recorded
    LEFT JOIN ref_flow_txs AS frames ON frames.tx_hash = recorded.tx_hash
), flagged AS (
    SELECT *, (unparsed OR missing_frame OR not_enriched OR without_trade OR sender_mismatch)
               AS unreconciled
    FROM checked
)
SELECT jsonb_build_object(
    'requested_from_ms', bounds.from_ms,
    'requested_until_ms', bounds.until_ms,
    'recorded_count', count(flagged.*),
    'accounts', COALESCE(
        (SELECT jsonb_agg(DISTINCT account ORDER BY account) FROM flagged WHERE account IS NOT NULL),
        '[]'::jsonb),
    'unparsed_tx_id_count', count(*) FILTER (WHERE flagged.unparsed),
    'missing_from_ref_flow_txs_count',
        count(*) FILTER (WHERE NOT flagged.unparsed AND flagged.missing_frame),
    'not_enriched_count', count(*) FILTER (WHERE flagged.not_enriched),
    'without_trade_rows_count', count(*) FILTER (WHERE flagged.without_trade),
    'sender_mismatch_count', count(*) FILTER (WHERE flagged.sender_mismatch),
    'unreconciled_count', count(*) FILTER (WHERE flagged.unreconciled),
    'unreconciled_tx_hashes', COALESCE(
        (SELECT jsonb_agg(tx_hash ORDER BY tx_hash)
         FROM (SELECT DISTINCT tx_hash FROM flagged
               WHERE unreconciled AND tx_hash IS NOT NULL
               ORDER BY tx_hash LIMIT 50) AS listed),
        '[]'::jsonb),
    'reconciled', count(*) FILTER (WHERE flagged.unreconciled) = 0
)
FROM bounds LEFT JOIN flagged ON true
GROUP BY bounds.from_ms, bounds.until_ms;
ROLLBACK;
