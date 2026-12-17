"""The configured logger must follow ``sys.stderr`` rather than pin the stream it saw first."""

from __future__ import annotations

import io

import pytest

from evalkit.logging import _stderr_logger_factory


def test_logger_writes_to_the_current_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    logger = _stderr_logger_factory()
    first = io.StringIO()
    monkeypatch.setattr("sys.stderr", first)
    logger.warning("one")
    first.close()  # e.g. a test's capture stream torn down after configure time
    second = io.StringIO()
    monkeypatch.setattr("sys.stderr", second)
    logger.warning("two")  # must not raise "I/O operation on closed file"
    assert second.getvalue() == "two\n"


def test_logger_drops_lines_when_stderr_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = io.StringIO()
    closed.close()
    monkeypatch.setattr("sys.stderr", closed)
    _stderr_logger_factory().error("ignored")
