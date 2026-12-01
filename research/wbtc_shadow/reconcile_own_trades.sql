-- Reconcile the bot's own recorded transactions with ref_flow ingestion.
-- Read-only. Reports counts and at most 50 public transaction hashes.
--
-- trade_transactions.timestamp is the time the bot recorded the trade, not the
-- block time, so widen the interval by a few minutes on both sides of the
-- interval used for the own-trade export.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
WITH bounds AS (
    SELECT :'from_ms'::bigint AS from_ms,
           :'until_ms'::bigint AS until_ms
), recorded AS (
    -- tx_id is the Display form of SentTx: `Tx(account=<account>, hash=<base58 hash>)`.
    -- A changed format leaves every row unparsed, which reports reconciled=false.
    SELECT parts[1] AS account, parts[2] AS tx_hash,
           transactions.from_token, transactions.to_token
    FROM trade_transactions AS transactions
    CROSS JOIN bounds
    LEFT JOIN LATERAL regexp_match(
        transactions.tx_id,
        '^Tx\(account=([^,() ]+), hash=([1-9A-HJ-NP-Za-km-z]{32,64})\)$'
    ) AS parts ON true
    WHERE transactions.timestamp >= to_timestamp(bounds.from_ms / 1000.0) AT TIME ZONE 'UTC'
      AND transactions.timestamp <= to_timestamp(bounds.until_ms / 1000.0) AT TIME ZONE 'UTC'
), checked AS (
    SELECT recorded.account,
           recorded.tx_hash,
           recorded.tx_hash IS NULL AS unparsed,
           recorded.tx_hash IS NOT NULL AND frames.tx_hash IS NULL AS missing_frame,
           frames.tx_hash IS NOT NULL AND frames.enriched_at IS NULL AS not_enriched,
           frames.enriched_at IS NOT NULL AND ingested.trade_rows = 0 AS without_trade,
           -- Ingestion writes trade_count and the rows together, so this only
           -- detects a damaged table, never a receipt the parser failed to return.
           frames.enriched_at IS NOT NULL AND ingested.trade_rows > 0
               AND frames.trade_count IS DISTINCT FROM ingested.trade_rows AS trade_count_mismatch,
           -- Independent of ingestion: the swap the bot recorded must appear among
           -- the ingested rows. A parser that dropped that receipt leaves no such row.
           ingested.trade_rows > 0 AND ingested.route_rows = 0 AS route_mismatch,
           ingested.trade_rows > 0 AND ingested.sender_rows < ingested.trade_rows AS sender_mismatch
    FROM recorded
    LEFT JOIN ref_flow_txs AS frames ON frames.tx_hash = recorded.tx_hash
    CROSS JOIN LATERAL (
        SELECT count(*) AS trade_rows,
               count(*) FILTER (WHERE trades.sender = recorded.account) AS sender_rows,
               count(*) FILTER (WHERE trades.token_in = recorded.from_token
                                  AND trades.token_out = recorded.to_token) AS route_rows
        FROM ref_flow_trades AS trades
        WHERE trades.tx_hash = recorded.tx_hash
    ) AS ingested
), flagged AS (
    -- The individual flags can overlap; unreconciled_count is authoritative.
    SELECT *, (unparsed OR missing_frame OR not_enriched OR without_trade
               OR trade_count_mismatch OR route_mismatch OR sender_mismatch) AS unreconciled
    FROM checked
)
SELECT jsonb_build_object(
    'requested_from_ms', bounds.from_ms,
    'requested_until_ms', bounds.until_ms,
    'valid_bounds', bounds.from_ms < bounds.until_ms,
    -- LEFT JOIN ... ON true keeps one output row when nothing was recorded; the
    -- all-NULL padded row is not counted by count(flagged.*) or by the filters.
    'recorded_count', count(flagged.*),
    'accounts', COALESCE(
        (SELECT jsonb_agg(DISTINCT account ORDER BY account) FROM flagged WHERE account IS NOT NULL),
        '[]'::jsonb),
    'unparsed_tx_id_count', count(*) FILTER (WHERE flagged.unparsed),
    'missing_from_ref_flow_txs_count', count(*) FILTER (WHERE flagged.missing_frame),
    'not_enriched_count', count(*) FILTER (WHERE flagged.not_enriched),
    'without_trade_rows_count', count(*) FILTER (WHERE flagged.without_trade),
    'trade_count_mismatch_count', count(*) FILTER (WHERE flagged.trade_count_mismatch),
    'route_mismatch_count', count(*) FILTER (WHERE flagged.route_mismatch),
    'sender_mismatch_count', count(*) FILTER (WHERE flagged.sender_mismatch),
    'unreconciled_count', count(*) FILTER (WHERE flagged.unreconciled),
    'unreconciled_tx_hashes', COALESCE(
        (SELECT jsonb_agg(tx_hash ORDER BY tx_hash)
         FROM (SELECT DISTINCT tx_hash FROM flagged
               WHERE unreconciled AND tx_hash IS NOT NULL
               ORDER BY tx_hash LIMIT 50) AS listed),
        '[]'::jsonb),
    -- An inverted or empty interval selects nothing and must not read as success.
    'reconciled', bounds.from_ms < bounds.until_ms
        AND count(*) FILTER (WHERE flagged.unreconciled) = 0
)
FROM bounds LEFT JOIN flagged ON true
GROUP BY bounds.from_ms, bounds.until_ms;
ROLLBACK;
