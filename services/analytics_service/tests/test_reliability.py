import asyncio
import json
import os
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pika
import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from redis.exceptions import ConnectionError as RedisConnectionError

from app import cache, dispatcher, migrate, store, worker
from app.main import app
from app.auth import User, current_user
from app.schemas import JobMessage, JobRequest


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_result_key_is_independent_of_job_and_separates_parameters(self):
        self.assertEqual(cache.result_key("Liverpool ", "2017/18"),
                         cache.result_key("Liverpool", "2017/18"))
        self.assertNotEqual(cache.result_key("Liverpool", "2017/18"),
                            cache.result_key("Arsenal", "2017/18"))
        self.assertNotEqual(cache.result_key("Liverpool", "2017/18"),
                            cache.result_key("Liverpool", "2018/19"))

    async def test_cache_failure_is_optional(self):
        with patch.object(cache, "command", AsyncMock(side_effect=RedisConnectionError())):
            self.assertEqual(await cache.read_result("key"), (None, "unavailable"))
            self.assertFalse(await cache.write_result("key", {}))

    async def test_corrupt_json_is_not_a_job_result(self):
        for value in ("invalid json", "[]", '{"team":"Liverpool"}'):
            with patch.object(cache, "command", AsyncMock(return_value=value)):
                self.assertEqual(await cache.read_result("key"), (None, "unavailable"))

    async def test_deadline_includes_slow_dns(self):
        async def stalled_dns(*args, **kwargs):
            await asyncio.sleep(10)
        loop = asyncio.get_running_loop()
        with patch.object(loop, "getaddrinfo", stalled_dns), patch.object(cache, "REDIS_DEADLINE", 0.1):
            start = time.monotonic()
            self.assertEqual(await cache.read_result("key"), (None, "unavailable"))
            self.assertLess(time.monotonic() - start, 0.5)


class ApiAndWorkerTests(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[current_user] = lambda: User(
            sub="test-user", roles=frozenset({"admin"})
        )
        self.addCleanup(app.dependency_overrides.clear)

    def test_saved_analyses_validation(self):
        valid = {"team": "Liverpool", "season": "2017/18", "title": "Liverpool"}
        with TestClient(app) as client, patch.object(store, "connect") as connect:
            for changes in ({"title": " "}, {"title": "x" * 121}, {"note": "x" * 2001},
                            {"note": "\x00"}, {"team": " "}, {"season": "2017"},
                            {"result": {"matches_total": 38}}):
                self.assertEqual(client.post("/saved-analyses", json={**valid, **changes}).status_code, 422)
            for fields in ({}, {"title": None}, {"note": None}, {"title": " "}, {"team": "Arsenal"}):
                self.assertEqual(client.patch("/saved-analyses/" + str(uuid4()), json=fields).status_code, 422)
            self.assertEqual(client.get("/saved-analyses?limit=101").status_code, 422)
            self.assertEqual(client.get("/saved-analyses?offset=-1").status_code, 422)
            self.assertEqual(client.delete("/saved-analyses/invalid-id").status_code, 422)
            connect.assert_not_called()

    def test_saved_analyses_database_failure_returns_503(self):
        with TestClient(app) as client, patch.object(store, "connect", side_effect=psycopg.OperationalError()):
            self.assertEqual(client.get("/saved-analyses").status_code, 503)
            self.assertEqual(client.post("/saved-analyses", json={"team": "Liverpool", "season": "2017/18", "title": "Test"}).status_code, 503)
            path = "/saved-analyses/" + str(uuid4())
            self.assertEqual(client.patch(path, json={"note": "note"}).status_code, 503)
            self.assertEqual(client.delete(path).status_code, 503)

    def test_api_contract_and_storage_outage(self):
        with TestClient(app) as client:
            with patch.object(store, "create_job", return_value="a" * 32):
                response = client.post("/analytics/jobs", json={"team": "Liverpool", "season": "2017/18"})
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json(), {"job_id": "a" * 32, "status": "queued"})
            self.assertEqual(client.post("/analytics/jobs", json={"team": " ", "season": "2017"}).status_code, 422)
            self.assertEqual(client.get("/analytics/team-weather").status_code, 404)
            with patch.object(store, "create_job", side_effect=psycopg.OperationalError()):
                self.assertEqual(client.post("/analytics/jobs", json={"team": "Liverpool", "season": "2017/18"}).status_code, 503)

    def test_temporary_and_permanent_errors(self):
        for status, expected in ((400, False), (404, False), (429, True), (503, True)):
            response = httpx.Response(status, request=httpx.Request("GET", "http://source/"))
            self.assertEqual(worker.temporary_error(httpx.HTTPStatusError("error", request=response.request,
                                                                         response=response)), expected)
        self.assertTrue(worker.temporary_error(httpx.ConnectError("offline")))
        self.assertFalse(worker.temporary_error(ValueError("No matches found")))

    def test_ack_only_after_durable_failure_or_success(self):
        channel, method = MagicMock(), SimpleNamespace(delivery_tag=1)
        message = JobMessage(job_id="a" * 32, team="Liverpool", season="2017/18")
        with patch.object(store, "claim_job", return_value="claimed"), \
             patch.object(worker, "run_calculation", return_value={"matches_total": 38}), \
             patch.object(store, "finish_job", side_effect=psycopg.OperationalError()):
            with self.assertRaises(psycopg.Error):
                worker.process_job(channel, method, None, message.model_dump_json(), loop=None)
            channel.basic_ack.assert_not_called()

    def test_duplicate_delivery_does_not_calculate(self):
        message = JobMessage(job_id="a" * 32, team="Liverpool", season="2017/18")
        channel = MagicMock()
        with patch.object(store, "claim_job", return_value="duplicate"), \
             patch.object(worker, "run_calculation") as calculate:
            worker.process_job(channel, SimpleNamespace(delivery_tag=1), None,
                               message.model_dump_json(), loop=None)
            calculate.assert_not_called()
            channel.basic_ack.assert_called_once_with(1)


@unittest.skipUnless(os.getenv("RUN_INTEGRATION_TESTS") == "1", "requires isolated analytics test database")
class PostgreSQLTests(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[current_user] = lambda: User(
            sub="test-user", roles=frozenset({"admin"})
        )
        self.addCleanup(app.dependency_overrides.clear)

    @classmethod
    def setUpClass(cls):
        # A separate temporary database: never truncate the project's jobs or outbox.
        cls.db_name = "analytics_test_" + uuid4().hex
        with store.connect() as conn:
            conn.autocommit = True
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cls.db_name)))
        cls.environment = patch.dict(os.environ, {"ANALYTICS_DB_NAME": cls.db_name})
        cls.environment.start()
        with store.connect() as conn:
            conn.execute(Path("/app/db/schema.sql").read_text())
        migrate.run()

    @classmethod
    def tearDownClass(cls):
        cls.environment.stop()
        with store.connect() as conn:
            conn.autocommit = True
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(cls.db_name)))

    def new_job(self):
        job_id = store.create_job(JobRequest(team="Liverpool", season="2017/18"))
        return JobMessage(job_id=job_id, team="Liverpool", season="2017/18")

    def test_migration_is_repeatable_and_preserves_existing_data(self):
        message = self.new_job()
        before = store.read_job(message.job_id)
        migrate.run()
        migrate.run()
        self.assertEqual(store.read_job(message.job_id), before)
        with store.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM analytics_schema_migrations").fetchone()["n"], 2)

    def test_saved_analyses_crud_with_real_database(self):
        with TestClient(app) as client:
            title = "Liverpool при Клоппе <script>alert('test')</script>"
            response = client.post("/saved-analyses", json={"team": "Liverpool", "season": "2017/18",
                                                          "title": title, "note": "Сравнить с 2018/19"})
            self.assertEqual(response.status_code, 201)
            record = response.json()
            path = "/saved-analyses/" + record["id"]
            self.assertEqual(record["title"], title)
            self.assertNotIn("result", record)
            records = client.get("/saved-analyses?limit=1&offset=0").json()
            self.assertEqual(records[0]["id"], record["id"])
            updated = client.patch(path, json={"title": "O'Brien'; DROP TABLE saved_analyses; --"}).json()
            self.assertEqual(updated["note"], record["note"])
            self.assertEqual(updated["created_at"], record["created_at"])
            self.assertGreater(updated["updated_at"], record["updated_at"])
            self.assertEqual(client.patch(path, json={"note": ""}).json()["note"], "")
            # Saved parameters still enter the regular asynchronous job pipeline.
            job = client.post("/analytics/jobs", json={"team": record["team"], "season": record["season"]})
            self.assertEqual(job.status_code, 202)
            self.assertEqual(client.delete(path).status_code, 204)
            self.assertEqual(client.patch(path, json={"title": "gone"}).status_code, 404)
            self.assertEqual(client.delete(path).status_code, 404)
            self.assertEqual(client.get("/saved-analyses").json(), [])

    def test_atomic_creation(self):
        message = self.new_job()
        with store.connect() as conn:
            event = conn.execute("SELECT payload FROM analytics_outbox WHERE job_id = %s",
                                 (message.job_id,)).fetchone()
            self.assertEqual(event["payload"]["attempt"], 1)
            before = conn.execute("SELECT count(*) AS n FROM analytics_jobs").fetchone()["n"]
        with patch.object(store, "enqueue", side_effect=RuntimeError("failure before commit")):
            with self.assertRaises(RuntimeError):
                self.new_job()
        with store.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM analytics_jobs").fetchone()["n"], before)

    def test_retry_limit_dlq_and_stale_delivery(self):
        message = self.new_job()
        for attempt in range(1, 4):
            message.attempt = attempt
            self.assertEqual(store.claim_job(message), "claimed")
            store.fail_job(message, "Source services unavailable", temporary=True)
            self.assertEqual(store.claim_job(message), "duplicate")
        job = store.read_job(message.job_id)
        self.assertEqual((job["status"], job["attempts"]), ("failed", 3))
        with store.connect() as conn:
            events = conn.execute("SELECT destination, available_at > now() AS delayed FROM analytics_outbox WHERE job_id = %s ORDER BY id",
                                  (message.job_id,)).fetchall()
        self.assertEqual(len(events), 4)
        self.assertTrue(events[1]["delayed"])
        self.assertTrue(events[2]["delayed"])
        self.assertEqual(events[3]["destination"], "analytics_jobs_dlq")

    def test_permanent_error_fails_without_retry(self):
        message = self.new_job()
        store.claim_job(message)
        store.fail_job(message, "No matches found", temporary=False)
        self.assertEqual(store.read_job(message.job_id)["status"], "failed")
        self.assertEqual(store.read_job(message.job_id)["attempts"], 1)

    def test_lease_recovery_and_fencing(self):
        message = self.new_job()
        store.claim_job(message)
        with store.connect() as conn:
            conn.execute("UPDATE analytics_jobs SET lease_until = now() - interval '1 second' WHERE job_id = %s",
                         (message.job_id,))
        store.recover_stale_jobs()
        store.finish_job(message, {"incorrect": "stale worker result"})
        job = store.read_job(message.job_id)
        self.assertEqual(job["status"], "queued")
        self.assertIsNone(job["result"])
        message.attempt = 2
        self.assertEqual(store.claim_job(message), "claimed")
        store.finish_job(message, {"matches_total": 38})
        self.assertEqual(store.read_job(message.job_id)["status"], "done")

    def test_confirm_failure_leaves_retryable_outbox(self):
        message = self.new_job()
        with patch.object(dispatcher.broker, "connect", side_effect=pika.exceptions.AMQPConnectionError()):
            dispatcher.dispatch_one()
        # Jobs remain durable even when publication fails; pending outbox is retained.
        self.assertEqual(store.read_job(message.job_id)["status"], "queued")
        with store.connect() as conn:
            self.assertGreater(conn.execute("SELECT count(*) AS n FROM analytics_outbox WHERE published_at IS NULL").fetchone()["n"], 0)

    def test_concurrent_query_lock(self):
        key = store.query_lock_key("same request")
        with store.connect() as first, store.connect() as second:
            self.assertTrue(first.execute("SELECT pg_try_advisory_xact_lock(%s) AS locked", (key,)).fetchone()["locked"])
            self.assertFalse(second.execute("SELECT pg_try_advisory_xact_lock(%s) AS locked", (key,)).fetchone()["locked"])


if __name__ == "__main__":
    unittest.main()


class AuthTests(unittest.TestCase):
    def tearDown(self):
        app.dependency_overrides.clear()

    def test_anonymous_access_denied(self):
        with TestClient(app) as client:
            self.assertEqual(client.get("/saved-analyses").status_code, 401)

    def test_viewer_cannot_save(self):
        app.dependency_overrides[current_user] = lambda: User(
            sub="viewer", roles=frozenset({"viewer"})
        )

        with TestClient(app) as client:
            response = client.post("/saved-analyses", json={
                "team": "Liverpool",
                "season": "2022/23",
                "title": "Test"
            })
            self.assertEqual(response.status_code, 403)
