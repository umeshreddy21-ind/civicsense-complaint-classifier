"""Privacy-first error reporting for the CivicSense preview."""

from __future__ import annotations

import logging
import os
from typing import Any

import sentry_sdk
from sentry_sdk.integrations.flask import FlaskIntegration


logger = logging.getLogger(__name__)


def scrub_error_event(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any]:
    """Keep exception type and stack locations while removing user/request data."""
    for key in ("request", "user", "breadcrumbs", "extra", "contexts", "message", "logentry"):
        event.pop(key, None)

    exception = event.get("exception")
    if isinstance(exception, dict):
        for value in exception.get("values", []):
            if not isinstance(value, dict):
                continue
            value.pop("value", None)
            stacktrace = value.get("stacktrace")
            if isinstance(stacktrace, dict):
                for frame in stacktrace.get("frames", []):
                    if isinstance(frame, dict):
                        for field in ("vars", "pre_context", "context_line", "post_context"):
                            frame.pop(field, None)

    threads = event.get("threads")
    if isinstance(threads, dict):
        for thread in threads.get("values", []):
            stacktrace = thread.get("stacktrace") if isinstance(thread, dict) else None
            if isinstance(stacktrace, dict):
                for frame in stacktrace.get("frames", []):
                    if isinstance(frame, dict):
                        for field in ("vars", "pre_context", "context_line", "post_context"):
                            frame.pop(field, None)

    # Flask transactions use route rules, but this is a final guard against query strings.
    transaction = event.get("transaction")
    if isinstance(transaction, str):
        event["transaction"] = transaction.split("?", 1)[0]
    return event


def initialize_error_monitoring(
    dsn: str | None = None,
    environment: str | None = None,
) -> bool:
    """Enable the Sentry-compatible Better Stack SDK only when a DSN is set."""
    configured_dsn = (dsn if dsn is not None else os.environ.get("BETTERSTACK_DSN", "")).strip()
    if not configured_dsn:
        return False

    configured_environment = environment or os.environ.get("SENTRY_ENVIRONMENT", "development")
    try:
        sentry_sdk.init(
            dsn=configured_dsn,
            environment=configured_environment,
            integrations=[FlaskIntegration()],
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            traces_sample_rate=0.0,
            before_send=scrub_error_event,
        )
    except Exception as exc:  # A monitoring misconfiguration must not prevent the app from starting.
        logger.warning("Better Stack monitoring is disabled (%s).", type(exc).__name__)
        return False
    return True


def capture_exception(error: BaseException | None = None) -> None:
    """Report a handled error when monitoring is enabled; otherwise remain a no-op."""
    sentry_sdk.capture_exception(error)

