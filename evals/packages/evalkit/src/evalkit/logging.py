"""Structured logging (structlog) — console for humans, JSON for machines."""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

_CONFIGURED = False


class _StderrLogger:
    """Writes each line to the *current* ``sys.stderr``.

    ``structlog.PrintLoggerFactory(file=sys.stderr)`` captures the stream object
    at configure time; if ``sys.stderr`` is later replaced (test capture, daemon
    redirection) and the old stream closed, every log call raises. Looking the
    stream up per call avoids that.
    """

    def msg(self, message: str) -> None:
        stream = sys.stderr
        if stream is None or getattr(stream, "closed", False):
            return
        print(message, file=stream, flush=True)

    log = debug = info = warn = warning = error = critical = exception = fatal = msg


def _stderr_logger_factory(*_args: Any) -> _StderrLogger:
    return _StderrLogger()


def configure_logging(level: str = "INFO", fmt: str = "console") -> None:
    """Idempotently configure structlog + stdlib logging."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    renderer: Any = (
        structlog.processors.JSONRenderer()
        if fmt == "json"
        else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )
    structlog.configure(
        processors=[*shared, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
        ),
        logger_factory=_stderr_logger_factory,
        cache_logger_on_first_use=True,
    )
    logging.basicConfig(level=level.upper(), stream=sys.stderr, format="%(message)s")
    _CONFIGURED = True


def get_logger(name: str, **bound: Any) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name, **bound)  # type: ignore[no-any-return]
