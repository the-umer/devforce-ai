"""Structured logs, with secrets removed."""

from __future__ import annotations

import logging
import sys

import structlog

from monitoring.redaction import redact

_REDACT_KEYS = ("password", "secret", "token", "authorization", "api_key", "cookie")


def _redact(_logger, _name, event_dict):
    for key, value in event_dict.items():
        if any(word in key.lower() for word in _REDACT_KEYS) and not key.endswith("_tokens"):
            event_dict[key] = "[removed]"
        elif isinstance(value, str):
            event_dict[key] = redact(value)
    return event_dict


def configure_logging(level: str = "INFO", as_json: bool = True) -> None:
    renderer = structlog.processors.JSONRenderer() if as_json else structlog.dev.ConsoleRenderer()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            _redact,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelNamesMapping()[level.upper()]),
        logger_factory=structlog.PrintLoggerFactory(sys.stdout),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str):
    return structlog.get_logger(component=name)
