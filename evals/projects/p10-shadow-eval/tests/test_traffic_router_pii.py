from __future__ import annotations

import json
from pathlib import Path

import pytest

from shadow_eval.pii import Pseudonymizer, pii_values, redact_request, scrub, scrub_text
from shadow_eval.router import RouterConfig, TrafficRouter, routing_report
from shadow_eval.traffic import (
    LoggedResponse,
    LogRecord,
    RequestLog,
    TrafficError,
    generate_traffic,
    traffic_mix,
)

from .conftest import requests


class TestTraffic:
    def test_deterministic(self) -> None:
        a = generate_traffic(300, seed=3)
        b = generate_traffic(300, seed=3)
        c = generate_traffic(300, seed=4)
        assert [q.model_dump() for q in a] == [q.model_dump() for q in b]
        assert [q.text for q in a] != [q.text for q in c]

    def test_shape(self) -> None:
        reqs = list(requests())
        assert len(reqs) == 6000
        assert len({q.request_id for q in reqs}) == len(reqs)
        times = [q.timestamp for q in reqs]
        assert times == sorted(times)
        # sessions are contiguous per tenant and share a cart
        by_session: dict[str, set[str]] = {}
        for q in reqs:
            by_session.setdefault(q.session_id, set()).add(q.cart_id)
        assert all(len(c) == 1 for c in by_session.values())
        assert 1 < len(reqs) / len(by_session) <= 5

    def test_mix_matches_profile(self) -> None:
        mix = traffic_mix(list(requests()))
        assert mix["requests"] == 6000
        assert mix["tenants"] <= 60
        assert set(mix) >= {"requests", "sessions", "tenants"}

    def test_parseable_requests_have_items(self) -> None:
        parsed = [q.items() for q in requests()[:500]]
        assert sum(p is not None for p in parsed) > 450

    def test_log_round_trip(self, tmp_path: Path) -> None:
        log = RequestLog.from_requests(requests()[:50])
        path = tmp_path / "log.jsonl"
        log.write(path)
        back = RequestLog.read(path)
        assert back.fingerprint == log.fingerprint
        assert [r.request for r in back.records] == [r.request for r in log.records]
        assert not back.has_responses
        assert len(RequestLog.read(path, limit=10).records) == 10

    def test_log_with_responses(self, tmp_path: Path) -> None:
        q = requests()[0]
        resp = LoggedResponse(
            version="prod-v1.4",
            reply="ok",
            cart_before=[],
            cart_after=[],
            latency_ms=10.0,
            cost_usd=0.0,
        )
        path = tmp_path / "log.jsonl"
        RequestLog([LogRecord(request=q, response=resp)], source="recorded").write(path)
        assert RequestLog.read(path).has_responses

    def test_bad_log_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "bad.jsonl"
        path.write_text('{"request": {"nope": 1}}\n')
        with pytest.raises(TrafficError):
            RequestLog.read(path)
        with pytest.raises(TrafficError):
            RequestLog.read(tmp_path / "missing.jsonl")
        empty = tmp_path / "empty.jsonl"
        empty.write_text("\n")
        with pytest.raises(TrafficError):
            RequestLog.read(empty)
        q = requests()[0]
        with pytest.raises(TrafficError):
            RequestLog.from_requests([q, q])


class TestRouter:
    def test_rate_and_stickiness(self) -> None:
        router = TrafficRouter(RouterConfig(rate=0.3))
        report = routing_report(router, list(requests()))
        assert report.sticky_violations == 0
        # 1,980 sessions: the share sits within ±4 points of the rate (≈ 4 SE).
        assert abs(report.unit_share - 0.3) < 0.04
        assert report.unit_share_lower < report.unit_share < report.unit_share_upper
        assert report.shadowed_requests > 0

    def test_monotone_in_rate(self) -> None:
        low = TrafficRouter(RouterConfig(rate=0.05))
        high = TrafficRouter(RouterConfig(rate=0.2))
        for q in requests()[:2000]:
            if low.routes(q):
                assert high.routes(q)

    def test_salt_changes_assignment(self) -> None:
        a = TrafficRouter(RouterConfig(rate=0.5, salt="a", unit="request"))
        b = TrafficRouter(RouterConfig(rate=0.5, salt="b", unit="request"))
        same = sum(a.routes(q) == b.routes(q) for q in requests()[:2000])
        assert 800 < same < 1200

    @pytest.mark.parametrize("unit", ["session", "user", "tenant", "request"])
    def test_units(self, unit: str) -> None:
        router = TrafficRouter(RouterConfig(rate=0.5, unit=unit))  # type: ignore[arg-type]
        assert routing_report(router, list(requests()[:1000])).sticky_violations == 0

    def test_full_rate_routes_everything(self) -> None:
        router = TrafficRouter(RouterConfig(rate=1.0))
        assert all(router.routes(q) for q in requests()[:200])

    def test_invalid_rate(self) -> None:
        with pytest.raises(ValueError, match="rate"):
            RouterConfig(rate=0.0)
        with pytest.raises(ValueError, match="rate"):
            RouterConfig(rate=1.5)


class TestPII:
    def test_scrub_text(self) -> None:
        text = "mail jo.doe+x@clinic.example from 203.0.113.9, call (555) 123-4567"
        out = scrub_text(text)
        assert "clinic.example" not in out
        assert "203.0.113.9" not in out
        assert "4567" not in out
        assert "[email]" in out
        assert "[ip]" in out
        assert "[phone]" in out

    def test_drug_codes_are_not_phone_numbers(self) -> None:
        out = scrub_text('"ndc": "00093-1048-01", call 555-123-4567 or +1 415 555 0100')
        assert "00093-1048-01" in out
        assert "4567" not in out
        assert "0100" not in out
        assert out.count("[phone]") == 2

    def test_scrub_nested(self) -> None:
        out = scrub({"a": ["x@y.example", {"b": "198.51.100.1"}], "n": 3})
        assert json.dumps(out).count("[") >= 2
        assert out["n"] == 3

    def test_pseudonyms_stable_keyed_and_unlinkable(self) -> None:
        p1 = Pseudonymizer(b"k" * 32)
        p2 = Pseudonymizer(b"j" * 32)
        assert p1("usr", "u1") == p1("usr", "u1")
        assert p1("usr", "u1") != p2("usr", "u1")
        assert p1("usr", "u1") != p1("ses", "u1")
        assert p1("usr", None) is None
        with pytest.raises(ValueError, match="16 bytes"):
            Pseudonymizer(b"short")

    def test_env_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("EVALKIT_SHADOW_PII_KEY", raising=False)
        assert Pseudonymizer.from_env(seed=1).key_source == "derived-from-seed"
        monkeypatch.setenv("EVALKIT_SHADOW_PII_KEY", "x" * 32)
        assert Pseudonymizer.from_env(seed=1).key_source == "env"

    def test_redacted_request_has_no_pii(self) -> None:
        reqs = list(requests()[:300])
        pseudo = Pseudonymizer(b"k" * 32)
        blob = json.dumps([redact_request(q, pseudo).model_dump(mode="json") for q in reqs])
        secrets = pii_values(reqs)
        assert secrets
        assert not [s for s in secrets if s in blob]
