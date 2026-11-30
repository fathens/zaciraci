import json
import os
from pathlib import Path
import subprocess
import unittest
import uuid
from urllib.parse import unquote, urlsplit, parse_qs

from analyze_wbtc_shadow import own_trade_index


@unittest.skipUnless(
    os.environ.get("WBTC_TEST_DATABASE_URL"), "requires isolated test PostgreSQL"
)
class ExportTests(unittest.TestCase):
    def test_export_enrichment_utc_and_unknown_pools(self):
        schema = "wbtc_test_" + uuid.uuid4().hex
        connection = urlsplit(os.environ["WBTC_TEST_DATABASE_URL"])
        query = parse_qs(connection.query)
        env = dict(os.environ, PGDATABASE=unquote(connection.path.lstrip("/")))
        for key, value in dict(
            PGHOST=query.get("host", [connection.hostname])[0],
            PGPORT=connection.port,
            PGUSER=connection.username,
            PGPASSWORD=connection.password,
        ).items():
            if value is not None:
                env[key] = unquote(str(value))

        def psql(*args, sql=None):
            return subprocess.run(
                ["psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", *args],
                input=sql,
                text=True,
                capture_output=True,
                check=True,
                env=env,
            ).stdout

        psql(sql=f"CREATE SCHEMA {schema}")
        env["PGOPTIONS"] = f"-c search_path={schema} -c timezone=Asia/Tokyo"
        try:
            psql(
                sql="""
                CREATE TABLE ref_flow_txs (block_time timestamp, enriched_at timestamp);
                CREATE TABLE ref_flow_trades
                  (receipt_id text, block_time timestamp, sender text, pool_ids int[]);
                INSERT INTO ref_flow_txs VALUES ('1970-01-01 00:00:01', NULL);
                INSERT INTO ref_flow_trades VALUES
                  ('known', '1970-01-01 00:00:01', 'bot.near', ARRAY[974]);
            """
            )

            def export():
                return json.loads(
                    psql(
                        "-v",
                        "sender=bot.near",
                        "-v",
                        "from_ms=0",
                        "-v",
                        "until_ms=10000",
                        "-f",
                        str(Path(__file__).with_name("export_own_trades.sql")),
                    )
                )

            incomplete = export()
            self.assertEqual(incomplete["pending_enrichment_count"], 1)
            self.assertIsNone(incomplete["covered_from_ms"])
            self.assertEqual(own_trade_index(incomplete), ([1], None, None))
            psql(
                sql="UPDATE ref_flow_txs SET enriched_at = '1970-01-02'; "
                "INSERT INTO ref_flow_txs VALUES ('1970-01-02', NULL)"
            )
            complete = export()
            self.assertEqual(complete["pending_enrichment_count"], 0)
            self.assertEqual(own_trade_index(complete), ([1], 0, 10))
            psql(
                sql="INSERT INTO ref_flow_trades VALUES "
                "('unknown', '1970-01-01 00:00:02', 'bot.near', ARRAY[1,NULL])"
            )
            with self.assertRaises(ValueError):
                own_trade_index(export())
        finally:
            psql(sql=f"DROP SCHEMA {schema} CASCADE")
