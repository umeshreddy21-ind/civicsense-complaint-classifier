"""Unit checks for Better Stack event privacy; these never send network events."""

from __future__ import annotations

import copy
import os
import unittest
from unittest.mock import patch

from monitoring import initialize_error_monitoring, scrub_error_event


class MonitoringPrivacyTests(unittest.TestCase):
    def test_scrubber_keeps_error_location_but_removes_complaint_and_request_data(self):
        complaint = "CANARY complaint text must never leave the app"
        event = {
            "event_id": "abc123",
            "message": complaint,
            "logentry": {"message": complaint},
            "request": {
                "url": f"https://example.test/submit?complaint_text={complaint}",
                "query_string": {"complaint_text": complaint},
                "data": {"complaint_text": complaint},
                "cookies": {"session": "private-session"},
                "headers": {"Authorization": "Bearer private-token"},
            },
            "user": {"id": "visitor-42", "ip_address": "203.0.113.3"},
            "breadcrumbs": {"values": [{"message": complaint}]},
            "extra": {"submitted_text": complaint},
            "contexts": {"request": {"body": complaint}},
            "transaction": "/submit?complaint_text=secret",
            "exception": {
                "values": [
                    {
                        "type": "RuntimeError",
                        "value": complaint,
                        "stacktrace": {"frames": [{"filename": "app.py", "lineno": 42, "vars": {"text": complaint}}]},
                    }
                ]
            },
        }

        sanitized = scrub_error_event(copy.deepcopy(event), {})
        serialized = repr(sanitized)
        for sensitive_value in (complaint, "private-session", "private-token", "203.0.113.3", "visitor-42"):
            self.assertNotIn(sensitive_value, serialized)
        self.assertNotIn("request", sanitized)
        self.assertNotIn("user", sanitized)
        self.assertNotIn("breadcrumbs", sanitized)
        self.assertNotIn("extra", sanitized)
        self.assertNotIn("contexts", sanitized)
        self.assertEqual(sanitized["transaction"], "/submit")
        self.assertEqual(sanitized["exception"]["values"][0]["type"], "RuntimeError")
        self.assertEqual(sanitized["exception"]["values"][0]["stacktrace"]["frames"][0]["lineno"], 42)
        self.assertNotIn("vars", sanitized["exception"]["values"][0]["stacktrace"]["frames"][0])

    def test_monitoring_is_noop_without_betterstack_dsn(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(initialize_error_monitoring())

    def test_monitoring_uses_privacy_settings_and_configured_environment(self):
        with patch("monitoring.sentry_sdk.init") as init:
            enabled = initialize_error_monitoring("https://example.invalid/abc", "production")
        self.assertTrue(enabled)
        options = init.call_args.kwargs
        self.assertEqual(options["environment"], "production")
        self.assertFalse(options["send_default_pii"])
        self.assertFalse(options["include_local_variables"])
        self.assertEqual(options["max_request_body_size"], "never")
        self.assertEqual(options["traces_sample_rate"], 0.0)
        self.assertIs(options["before_send"], scrub_error_event)


if __name__ == "__main__":
    unittest.main()
