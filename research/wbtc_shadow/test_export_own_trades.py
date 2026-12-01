import json
import os
from pathlib import Path
import subprocess
import unittest
import uuid
from urllib.parse import unquote, urlsplit
from unittest.mock import patch

from analyze_wbtc_shadow import RECEIPT_MARGIN_MS, own_trade_index


def isolated_conninfo(url):
    connection = urlsplit(url)
    if (
        connection.scheme not in ("postgres", "postgresql")
        or connection.hostname not in ("localhost", "127.0.0.1", "::1")
        or connection.query
        or connection.fragment
        or not connection.username
        or not connection.port
        or not connection.path.lstrip("/")
        or "test"
        not in (
            unquote(connection.username or "")
            + "/"
            + unquote(connection.path.lstrip("/"))
        ).lower()
    ):
        raise ValueError(
            "Require explicit loopback URL with test in user or database, port and no query"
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
            conninfo, env = isolated_conninfo(
                "postgresql://tester:secret@localhost:5433/testdb"
            )
        self.assertEqual({key for key in env if key.startswith("PG")}, {"PGPASSWORD"})
        self.assertEqual(env["PGPASSWORD"], "secret")
        self.assertNotIn("secret", conninfo)
        self.assertIn("hostaddr='127.0.0.1'", conninfo)
        self.assertIn(f"passfile='{os.devnull}'", conninfo)

    def test_nonlocal_or_implicit_connections_are_rejected(self):
        for url in (
            "postgresql://tester@production:5432/testdb",
            "postgresql:///testdb",
            "postgresql://tester@localhost/testdb",
            "postgresql://tester@localhost:5432/testdb?host=production",
            "postgresql://tester@localhost:5432/testdb?service=production",
            "postgresql://readonly@localhost:16380/zaciraci",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                isolated_conninfo(url)

    def test_test_marker_can_be_in_user_or_database(self):
        for url in (
            "postgresql://tester@localhost:5432/db",
            "postgresql://user@127.0.0.1:5432/TEST_db",
            "postgresql://user@[::1]:5432/%74estdb",
        ):
            with self.subTest(url=url):
                conninfo, _ = isolated_conninfo(url)
                self.assertIn("hostaddr=", conninfo)


class ExportTests(unittest.TestCase):
    def test_export_enrichment_utc_and_unknown_pools(self):
        schema = "wbtc_test_" + uuid.uuid4().hex
        url = os.environ.get("WBTC_TEST_DATABASE_URL")
        if not url:
            if os.environ.get("CI") == "true":
                self.fail("CI requires WBTC_TEST_DATABASE_URL")
            self.skipTest("requires isolated test PostgreSQL")
        conninfo, env = isolated_conninfo(url)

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
                CREATE TABLE ref_flow_txs (LIKE public.ref_flow_txs INCLUDING CONSTRAINTS INCLUDING DEFAULTS);
                CREATE TABLE ref_flow_trades (LIKE public.ref_flow_trades INCLUDING CONSTRAINTS INCLUDING DEFAULTS);
                INSERT INTO ref_flow_txs (tx_hash, block_time) VALUES ('known_tx', '1970-01-01 00:00:01');
                INSERT INTO ref_flow_trades
                  (receipt_id, tx_hash, block_height, block_time, sender, route, pool_ids,
                   hop_tokens_in, hop_tokens_out, hop_amounts_in, hop_amounts_out,
                   token_in, amount_in, token_out, amount_out)
                VALUES ('known', 'known_tx', 1, '1970-01-01 00:00:01', 'bot.near', 'swap', ARRAY[974],
                        ARRAY['near'], ARRAY['btc'], ARRAY[1], ARRAY[1], 'near', 1, 'btc', 1);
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
                sql="UPDATE ref_flow_txs SET enriched_at = '1970-01-02', trade_count=1; "
                "INSERT INTO ref_flow_txs (tx_hash, block_time) VALUES ('outside', '1970-01-02'); "
                "INSERT INTO ref_flow_txs (tx_hash, block_time, enriched_at, trade_count) "
                "VALUES ('zero', '1970-01-01 00:00:02', '1970-01-02', 0)"
            )
            complete = export()
            self.assertEqual(complete["pending_enrichment_count"], 0)
            self.assertEqual(own_trade_index(complete), ([1], 0, 10))
            self.assertEqual(complete["receipt_margin_ms"], RECEIPT_MARGIN_MS)
            self.assertEqual(complete["completeness_from_ms"], -RECEIPT_MARGIN_MS)
            psql(sql="INSERT INTO ref_flow_txs (tx_hash, block_time) "
                     "VALUES ('delayed', '1969-12-31 23:59:59'), "
                     "('before_guard', '1969-12-31 23:49:59')")
            delayed = export()
            self.assertEqual(delayed["pending_enrichment_count"], 1)
            self.assertIsNone(delayed["covered_from_ms"])
            self.assertEqual(own_trade_index(delayed), ([1], None, None))
            psql(sql="DELETE FROM ref_flow_txs WHERE tx_hash IN ('delayed', 'before_guard')")
            self.assertEqual(own_trade_index(export()), ([1], 0, 10))
            for attempts in (1, 3):
                psql(
                    sql=f"UPDATE ref_flow_txs SET attempts={attempts}, trade_count=0 WHERE tx_hash='known_tx'"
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
            with self.assertRaises(subprocess.CalledProcessError):
                psql(
                    sql="UPDATE ref_flow_txs SET trade_count=NULL WHERE tx_hash='known_tx'"
                )
            with self.assertRaises(subprocess.CalledProcessError):
                psql(sql="UPDATE ref_flow_trades SET pool_ids=ARRAY[NULL::integer]")
            malformed = export()
            malformed["trades"][0]["pools"] = [None]
            with self.assertRaises(ValueError):
                own_trade_index(malformed)
        finally:
            psql(sql=f"DROP SCHEMA {schema} CASCADE")


class ReconcileTests(unittest.TestCase):
    def test_recorded_transactions_are_matched_to_ref_flow(self):
        schema = "wbtc_test_" + uuid.uuid4().hex
        url = os.environ.get("WBTC_TEST_DATABASE_URL")
        if not url:
            if os.environ.get("CI") == "true":
                self.fail("CI requires WBTC_TEST_DATABASE_URL")
            self.skipTest("requires isolated test PostgreSQL")
        conninfo, env = isolated_conninfo(url)

        def psql(*args, sql=None):
            return subprocess.run(
                ["psql", "-X", "-qAt", "-w", "-d", conninfo, "-v", "ON_ERROR_STOP=1", *args],
                input=sql, text=True, capture_output=True, check=True, env=env,
            ).stdout

        def reconcile(until_ms=10000):
            return json.loads(
                psql(
                    "-v", "from_ms=0", "-v", f"until_ms={until_ms}",
                    "-f", str(Path(__file__).with_name("reconcile_own_trades.sql")),
                )
            )

        def record(name, second=1):
            return (
                "INSERT INTO trade_transactions (tx_id, trade_batch_id, from_token, "
                "from_amount, to_token, to_amount, timestamp, evaluation_period_id) "
                f"VALUES ('{name}', 'batch', 'near', 1, 'btc', 1, "
                f"'1970-01-01 00:00:{second:02d}', 'period');"
            )

        def trade(tx_hash, sender, token_out="btc"):
            return (
                "INSERT INTO ref_flow_trades (receipt_id, tx_hash, block_height, block_time, "
                "sender, route, pool_ids, hop_tokens_in, hop_tokens_out, hop_amounts_in, "
                "hop_amounts_out, token_in, amount_in, token_out, amount_out) "
                f"VALUES ('r_{tx_hash}', '{tx_hash}', 1, '1970-01-01 00:00:01', '{sender}', "
                f"'swap', ARRAY[974], ARRAY['near'], ARRAY['{token_out}'], ARRAY[1], ARRAY[1], "
                f"'near', 1, '{token_out}', 1);"
            )

        good, late, bare, alien, absent, partial, detour = (letter * 44 for letter in "ABCDEFG")
        psql(sql=f"CREATE SCHEMA {schema}")
        env["PGOPTIONS"] = f"-c search_path={schema} -c timezone=Asia/Tokyo"
        try:
            psql(
                sql="CREATE TABLE ref_flow_txs (LIKE public.ref_flow_txs INCLUDING CONSTRAINTS INCLUDING DEFAULTS);"
                "CREATE TABLE ref_flow_trades (LIKE public.ref_flow_trades INCLUDING CONSTRAINTS INCLUDING DEFAULTS);"
                "CREATE TABLE trade_transactions (LIKE public.trade_transactions INCLUDING CONSTRAINTS INCLUDING DEFAULTS);"
            )
            empty = reconcile()
            self.assertTrue(empty["valid_bounds"])
            self.assertEqual(empty["recorded_count"], 0)
            self.assertEqual(empty["accounts"], [])
            self.assertTrue(empty["reconciled"])
            psql(
                sql=record(f"Tx(account=bot.near, hash={good})")
                + "INSERT INTO ref_flow_txs (tx_hash, block_time, enriched_at, trade_count) "
                f"VALUES ('{good}', '1970-01-01 00:00:01', '1970-01-02', 1);"
                + trade(good, "bot.near")
                # A well-formed id outside the interval must not be counted.
                + record(f"Tx(account=bot.near, hash={absent})", second=20)
            )
            matched = reconcile()
            self.assertEqual(matched["recorded_count"], 1)
            self.assertEqual(matched["accounts"], ["bot.near"])
            self.assertEqual(matched["unreconciled_count"], 0)
            self.assertTrue(matched["reconciled"])
            psql(
                sql=record(f"Tx(account=bot.near, hash={late})", 2)
                + record(f"Tx(account=bot.near, hash={bare})", 3)
                + record(f"Tx(account=bot.near, hash={alien})", 4)
                + record(f"Tx(account=bot.near, hash={absent})", 5)
                + record("not a transaction id", 6)
                # Trailing junk must fail the anchored pattern, not match its prefix.
                + record(f"Tx(account=bot.near, hash={good})x", 7)
                + record(f"Tx(account=bot.near, hash={partial})", 8)
                + record(f"Tx(account=bot.near, hash={detour})", 9)
                + "INSERT INTO ref_flow_txs (tx_hash, block_time) "
                f"VALUES ('{late}', '1970-01-01 00:00:02');"
                "INSERT INTO ref_flow_txs (tx_hash, block_time, enriched_at, trade_count) VALUES "
                f"('{bare}', '1970-01-01 00:00:03', '1970-01-02', 0), "
                f"('{alien}', '1970-01-01 00:00:04', '1970-01-02', 1), "
                # A damaged table: the frame claims two rows, one exists.
                f"('{partial}', '1970-01-01 00:00:08', '1970-01-02', 2), "
                # The parser kept an unrelated receipt and lost the recorded near->btc
                # swap. Ingestion is self-consistent, so only the route check sees it.
                f"('{detour}', '1970-01-01 00:00:09', '1970-01-02', 1);"
                + trade(alien, "other.near")
                + trade(partial, "bot.near")
                + trade(detour, "bot.near", token_out="usdt")
            )
            broken = reconcile()
            self.assertEqual(broken["recorded_count"], 9)
            self.assertEqual(broken["trade_count_mismatch_count"], 1)
            self.assertEqual(broken["route_mismatch_count"], 1)
            self.assertEqual(broken["not_enriched_count"], 1)
            self.assertEqual(broken["without_trade_rows_count"], 1)
            self.assertEqual(broken["sender_mismatch_count"], 1)
            self.assertEqual(broken["missing_from_ref_flow_txs_count"], 1)
            self.assertEqual(broken["unparsed_tx_id_count"], 2)
            self.assertEqual(broken["unreconciled_count"], 8)
            self.assertEqual(
                broken["unreconciled_tx_hashes"],
                sorted([late, bare, alien, absent, partial, detour]),
            )
            self.assertFalse(broken["reconciled"])
            self.assertEqual(reconcile(until_ms=1500)["unreconciled_count"], 0)
            for until_ms in (0, -5):
                inverted = reconcile(until_ms=until_ms)
                self.assertFalse(inverted["valid_bounds"])
                self.assertFalse(inverted["reconciled"])
        finally:
            psql(sql=f"DROP SCHEMA {schema} CASCADE")
