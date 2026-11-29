BEGIN READ ONLY;
WITH bounds AS (
    SELECT :'sender'::text AS sender,
           :'from_ms'::bigint AS from_ms,
           :'until_ms'::bigint AS until_ms
)
SELECT jsonb_build_object(
    'sender', bounds.sender,
    'covered_from_ms', bounds.from_ms,
    'covered_until_ms', bounds.until_ms,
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
          AND 974 = ANY(trades.pool_ids)
          AND trades.block_time >= to_timestamp(bounds.from_ms / 1000.0) AT TIME ZONE 'UTC'
          AND trades.block_time <= to_timestamp(bounds.until_ms / 1000.0) AT TIME ZONE 'UTC'
    ), '[]'::jsonb)
)
FROM bounds;
ROLLBACK;
