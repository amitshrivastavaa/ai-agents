"""The self-test's checks, at small scale, plus its persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from shadow_eval.selftest import (
    ShadowSelfTest,
    check_alert_delivery,
    check_calibration,
    check_isolation,
    check_logged_replay,
    check_proxy,
    check_router,
    load_selftest,
    save_selftest,
)
from shadow_eval.traffic import RequestLog

from .conftest import requests


async def test_checks_pass_and_round_trip(tmp_path: Path) -> None:
    checks = [check_router(), *check_calibration(quick=True)]
    checks.extend(await check_isolation(1500))
    checks.append(await check_logged_replay(800))
    checks.append(await check_alert_delivery(RequestLog.from_requests(requests()[:3000]), tmp_path))
    checks.append(await check_proxy(list(requests()[:30])))
    failed = [(c.name, c.detail) for c in checks if not c.passed]
    assert not failed
    result = ShadowSelfTest(
        created_at=datetime.now(UTC),
        duration_s=1.0,
        quick=True,
        traffic_requests=3000,
        checks=checks,
        experiments=[],
    )
    assert result.passed
    save_selftest(result, tmp_path)
    loaded = load_selftest(tmp_path)
    assert loaded is not None
    assert [c.name for c in loaded.checks] == [c.name for c in checks]
    assert load_selftest(tmp_path / "empty") is None
