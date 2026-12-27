"""Security tests for the temporary database identity diagnostic."""

from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError

from app import _database_diagnostic_snapshot, create_app
from database import Complaint, User, db


ROOT = Path(__file__).resolve().parents[1]
TEST_TOKEN = "test-only-token-" + ("x" * 48)


class ReadyClassifier:
    ready = True


class DatabaseDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {"RENDER": "true", "DB_DIAGNOSTIC_TOKEN": TEST_TOKEN},
            clear=True,
        )
        self.environment.start()
        self.temp_directory = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        database_path = Path(self.temp_directory.name) / "diagnostic.sqlite"
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-diagnostic-secret-key-long-enough-32",
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path.as_posix()}",
            },
            classifier=ReadyClassifier(),
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            db.metadata.create_all(bind=db.engine, tables=[User.__table__, Complaint.__table__])
            self.engine = db.engine

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            self.engine.dispose()
        self.environment.stop()
        self.temp_directory.cleanup()

    def test_missing_and_invalid_authentication_are_rejected(self):
        missing = self.client.get("/internal/db-diagnostic")
        invalid = self.client.get(
            "/internal/db-diagnostic",
            headers={"X-DB-Diagnostic-Token": "wrong-test-token"},
        )
        self.assertEqual(missing.status_code, 403)
        self.assertEqual(invalid.status_code, 403)
        self.assertNotIn(TEST_TOKEN, missing.get_data(as_text=True))
        self.assertNotIn(TEST_TOKEN, invalid.get_data(as_text=True))

    def test_endpoint_is_hidden_when_no_strong_token_is_configured(self):
        with patch.dict(os.environ, {"DB_DIAGNOSTIC_TOKEN": "too-short"}):
            response = self.client.get("/internal/db-diagnostic")
        self.assertEqual(response.status_code, 404)

    def test_valid_authentication_returns_minimal_identity_and_table_presence(self):
        response = self.client.get(
            "/internal/db-diagnostic",
            headers={"X-DB-Diagnostic-Token": TEST_TOKEN},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(
            set(response.json),
            {
                "connection_status", "database_provider", "current_database",
                "current_user", "current_schema", "server_version",
                "server_address", "tables",
            },
        )
        self.assertEqual(response.json["connection_status"], "ok")
        self.assertEqual(response.json["database_provider"], "sqlite")
        self.assertIsNone(response.json["current_database"])
        self.assertEqual(response.json["tables"], {
            "users": True, "complaints": True, "complaint_status_history": False,
        })
        self.assertNotIn(TEST_TOKEN, response.get_data(as_text=True))

    def test_database_connection_failure_is_generic_and_does_not_log_details(self):
        with patch.object(
            self.engine,
            "connect",
            side_effect=SQLAlchemyError(f"driver detail {TEST_TOKEN}"),
        ):
            with self.assertLogs(self.app.logger.name, level="WARNING") as captured:
                response = self.client.get(
                    "/internal/db-diagnostic",
                    headers={"X-DB-Diagnostic-Token": TEST_TOKEN},
                )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {
            "connection_status": "unavailable", "database_provider": "sqlite",
        })
        self.assertNotIn(TEST_TOKEN, response.get_data(as_text=True))
        self.assertNotIn(TEST_TOKEN, "\n".join(captured.output))
        self.assertNotIn("driver detail", "\n".join(captured.output))

    def test_diagnostic_does_not_issue_database_write_statements(self):
        statements = []

        def record_statement(_connection, _cursor, statement, _parameters, _context, _many):
            statements.append(statement.lstrip().split(None, 1)[0].upper())

        event.listen(self.engine, "before_cursor_execute", record_statement)
        try:
            response = self.client.get(
                "/internal/db-diagnostic",
                headers={"X-DB-Diagnostic-Token": TEST_TOKEN},
            )
        finally:
            event.remove(self.engine, "before_cursor_execute", record_statement)
        self.assertEqual(response.status_code, 200)
        forbidden = {"INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "TRUNCATE"}
        self.assertFalse(forbidden.intersection(statements), statements)

    def test_postgresql_identity_query_is_read_only_and_reports_expected_fields(self):
        class FakeConnection:
            dialect = SimpleNamespace(name="postgresql")

            def __init__(self):
                self.in_transaction = False
                self.read_only = False
                self.closed = False
                self.query = ""

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.closed = True

            @contextmanager
            def begin(self):
                self.in_transaction = True
                try:
                    yield self
                finally:
                    self.in_transaction = False

            def exec_driver_sql(self, statement):
                self.read_only = statement == "SET TRANSACTION READ ONLY"

            def execute(self, statement):
                self.query = str(statement)
                if not self.in_transaction or not self.read_only:
                    raise AssertionError("Identity query must run in a read-only transaction")
                row = {
                    "current_database": "neondb",
                    "database_role": "app_role",
                    "current_schema": "public",
                    "server_version": "PostgreSQL 17.0",
                    "server_address": "192.0.2.1",
                }
                return SimpleNamespace(mappings=lambda: SimpleNamespace(one=lambda: row))

        class FakeEngine:
            dialect = SimpleNamespace(name="postgresql")

            def __init__(self, connection):
                self.connection = connection

            def connect(self):
                return self.connection

        connection = FakeConnection()
        inspector = SimpleNamespace(
            has_table=lambda name, schema=None: name != "complaint_status_history" and schema == "public"
        )
        with patch("app.inspect", return_value=inspector):
            result = _database_diagnostic_snapshot(FakeEngine(connection))

        self.assertTrue(connection.closed)
        self.assertIn("current_database()", connection.query)
        self.assertEqual(result["current_database"], "neondb")
        self.assertEqual(result["current_user"], "app_role")
        self.assertEqual(result["current_schema"], "public")
        self.assertEqual(result["server_version"], "PostgreSQL 17.0")
        self.assertEqual(result["server_address"], "192.0.2.1")
        self.assertEqual(result["tables"], {
            "users": True, "complaints": True, "complaint_status_history": False,
        })


if __name__ == "__main__":
    unittest.main()
