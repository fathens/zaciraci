import json
import os
from pathlib import Path
import subprocess
import unittest
import uuid
from urllib.parse import unquote, urlsplit
from unittest.mock import patch

from analyze_wbtc_shadow import own_trade_index


def test_connection(url):
    connection = urlsplit(url)
    if (
        connection.scheme not in ("postgres", "postgresql")
        or connection.hostname not in ("localhost", "127.0.0.1", "::1")
        or connection.query
        or connection.fragment
        or not connection.username
        or not connection.port
        or not connection.path.lstrip("/")
    ):
        raise ValueError(
            "Require explicit loopback test URL with user, port, database and no query"
        )
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env["PGPASSWORD"] = unquote(connection.password or "")

    def quote(value):
        return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"

    parameters = dict(
        host=connection.hostname,
        hostaddr="::1" if connection.hostname == "::1" else "127.0.0.1",
        port=connection.port,
        user=unquote(connection.username),
        dbname=unquote(connection.path.lstrip("/")),
        passfile=os.devnull,
        sslmode="disable",
        connect_timeout=5,
    )
    return " ".join(f"{key}={quote(value)}" for key, value in parameters.items()), env


class ConnectionTests(unittest.TestCase):
    def test_environment_cannot_redirect_connection(self):
        with patch.dict(
            os.environ,
            {
                key: "hostile"
                for key in (
                    "PGSERVICE",
                    "PGSERVICEFILE",
                    "PGHOSTADDR",
                    "PGOPTIONS",
                    "PGPASSFILE",
                    "PGPASSWORD",
                )
            },
        ):
            conninfo, env = test_connection(
                "postgresql://tester:secret@localhost:5433/testdb"
            )
        self.assertEqual({key for key in env if key.startswith("PG")}, {"PGPASSWORD"})
        self.assertEqual(env["PGPASSWORD"], "secret")
        self.assertNotIn("secret", conninfo)
        self.assertIn("hostaddr='127.0.0.1'", conninfo)
        self.assertIn(f"passfile='{os.devnull}'", conninfo)

    def test_nonlocal_or_implicit_connections_are_rejected(self):
        for url in (
            "postgresql://user@production:5432/db",
            "postgresql:///db",
            "postgresql://user@localhost/db",
            "postgresql://user@localhost:5432/db?host=production",
            "postgresql://user@localhost:5432/db?service=production",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                test_connection(url)


class ExportTests(unittest.TestCase):
    def test_export_enrichment_utc_and_unknown_pools(self):
        schema = "wbtc_test_" + uuid.uuid4().hex
        url = os.environ.get("WBTC_TEST_DATABASE_URL")
        if not url:
            if os.environ.get("CI") == "true":
                self.fail("CI requires WBTC_TEST_DATABASE_URL")
            self.skipTest("requires isolated test PostgreSQL")
        conninfo, env = test_connection(url)

        def psql(*args, sql=None):
            return subprocess.run(
                [
                    "psql",
                    "-X",
                    "-qAt",
                    "-w",
                    "-d",
                    conninfo,
                    "-v",
                    "ON_ERROR_STOP=1",
                    *args,
                ],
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
                CREATE TABLE ref_flow_txs (block_time timestamp, enriched_at timestamp,
                                          attempts smallint DEFAULT 0, trade_count smallint);
                CREATE TABLE ref_flow_trades
                  (receipt_id text, block_time timestamp, sender text, pool_ids int[]);
                INSERT INTO ref_flow_txs (block_time, enriched_at) VALUES ('1970-01-01 00:00:01', NULL);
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
                "INSERT INTO ref_flow_txs (block_time, enriched_at) VALUES ('1970-01-02', NULL)"
            )
            complete = export()
            self.assertEqual(complete["pending_enrichment_count"], 0)
            self.assertEqual(own_trade_index(complete), ([1], 0, 10))
            for attempts in (1, 3):
                psql(
                    sql=f"UPDATE ref_flow_txs SET attempts={attempts}, trade_count=0 WHERE enriched_at IS NOT NULL"
                )
                isolated = export()
                self.assertEqual(isolated["pending_enrichment_count"], 0)
                self.assertEqual(isolated["isolated_count"], int(attempts >= 3))
                self.assertEqual(isolated["uncertain_enrichment_count"], 1)
                self.assertIsNone(isolated["covered_until_ms"])
                self.assertEqual(own_trade_index(isolated), ([1], None, None))
            psql(
                sql="UPDATE ref_flow_txs SET trade_count=1 WHERE enriched_at IS NOT NULL"
            )
            self.assertEqual(own_trade_index(export()), ([1], 0, 10))
            psql(
                sql="INSERT INTO ref_flow_trades VALUES "
                "('unknown', '1970-01-01 00:00:02', 'bot.near', ARRAY[1,NULL])"
            )
            with self.assertRaises(ValueError):
                own_trade_index(export())
        finally:
            psql(sql=f"DROP SCHEMA {schema} CASCADE")
