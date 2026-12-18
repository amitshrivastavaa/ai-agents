"""Alerting on negative deviations.

When a monitor's sequential test rejects, the :class:`AlertManager` builds one
:class:`ShadowAlert` (de-duplicated per experiment and metric: the e-process
decision is final, so re-alerting would only be noise) and delivers it to
every configured sink:

* :class:`LogSink` — a structured log event (``shadow_alert``);
* :class:`JsonlSink` — appends to a JSONL file other tooling can tail;
* :class:`WebhookSink` — POSTs JSON to a URL, signed with HMAC-SHA256 over
  ``"<timestamp>.<body>"`` in ``X-Shadow-Signature: t=<ts>,v1=<hex>`` so the
  receiver can verify origin and reject replays. ``format="slack"`` sends a
  Slack-compatible ``text`` + ``blocks`` payload instead of the raw alert.

A failing sink never stops the experiment: the failure is recorded on the
alert's delivery log.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field

from evalkit.logging import get_logger
from shadow_eval.metrics import MetricId, MonitorState, Severity

log = get_logger("shadow_eval.alerts")


class Delivery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sink: str
    ok: bool
    detail: str = ""


class ShadowAlert(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    experiment_id: str
    metric: MetricId
    label: str
    severity: Severity
    kind: Literal["regression", "guardrail_breach"]
    pair_index: int
    request_id: str | None
    raised_at: datetime
    traffic_time: datetime | None
    """Timestamp of the request whose pair triggered the alert."""
    estimate: float | None
    lower: float
    upper: float
    e_value_log10: float
    alpha: float
    message: str
    deliveries: list[Delivery] = Field(default_factory=list)


def describe(state: MonitorState) -> str:
    """One line saying what fired: the anytime-valid test, not the estimate band.

    The alert is the betting test's e-value reaching 1/α. The confidence
    sequence is a separate (more conservative) estimate of the effect and can
    still include zero at that moment; it is reported in the UI, not here.
    """
    cfg = state.config
    test = (
        f"e-value 10^{state.e_value_log10:.1f} ≥ 1/α = {1 / cfg.alpha:,.0f}, "
        f"anytime-valid p ≤ {state.p_value:.3g}"
    )
    if cfg.shape == "paired_difference":
        est = state.estimate or 0.0
        return (
            f"{cfg.label}: shadow is worse than production by {-est * 100:.1f} pts after "
            f"{state.n:,} pairs ({test})"
        )
    share = state.estimate or 0.0
    return (
        f"{cfg.label}: shadow exceeds production by more than {cfg.tolerance:.0%} on "
        f"{share:.0%} of requests after {state.n:,} pairs ({test})"
    )


class AlertSink(Protocol):
    @property
    def name(self) -> str: ...

    def send(self, alert: ShadowAlert) -> Delivery: ...


class LogSink:
    name = "log"

    def send(self, alert: ShadowAlert) -> Delivery:
        log.warning(
            "shadow_alert",
            experiment=alert.experiment_id,
            metric=alert.metric,
            severity=alert.severity,
            pair=alert.pair_index,
            message=alert.message,
        )
        return Delivery(sink=self.name, ok=True)


class JsonlSink:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.name = f"jsonl:{path.name}"

    def send(self, alert: ShadowAlert) -> Delivery:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(alert.model_dump_json(exclude={"deliveries"}) + "\n")
        except OSError as exc:
            return Delivery(sink=self.name, ok=False, detail=str(exc))
        return Delivery(sink=self.name, ok=True)


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={mac.hexdigest()}"


def verify_signature(
    secret: str, header: str, body: bytes, *, now: int | None = None, max_age_s: int = 300
) -> bool:
    """Receiver-side check of ``X-Shadow-Signature`` (constant-time, with replay window)."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = int(parts["t"])
        given = parts["v1"]
    except (KeyError, ValueError):
        return False
    if abs((now if now is not None else int(time.time())) - ts) > max_age_s:
        return False
    expected = sign(secret, ts, body).split("v1=", 1)[1]
    return hmac.compare_digest(expected, given)


def slack_payload(alert: ShadowAlert) -> dict[str, Any]:
    icon = ":rotating_light:" if alert.severity == "critical" else ":warning:"
    return {
        "text": f"{icon} Shadow {alert.kind.replace('_', ' ')}: {alert.message}",
        "blocks": [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"{icon} *{alert.label}* — {alert.kind.replace('_', ' ')} "
                    f"({alert.severity})\n{alert.message}",
                },
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"experiment `{alert.experiment_id}` · pair {alert.pair_index:,} · "
                        f"e-value 10^{alert.e_value_log10:.1f} · α {alert.alpha}",
                    }
                ],
            },
        ],
    }


class WebhookSink:
    def __init__(
        self,
        url: str,
        *,
        secret: str | None = None,
        format: Literal["json", "slack"] = "json",
        timeout_s: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not url.startswith(("https://", "http://")):
            raise ValueError("webhook url must be http(s)")
        self.url = url
        self.secret = secret
        self.format = format
        self.timeout_s = timeout_s
        self._transport = transport
        self.name = f"webhook:{httpx.URL(url).host}"

    def send(self, alert: ShadowAlert) -> Delivery:
        payload = (
            slack_payload(alert)
            if self.format == "slack"
            else alert.model_dump(mode="json", exclude={"deliveries"})
        )
        body = json.dumps(payload, sort_keys=True).encode()
        headers = {"content-type": "application/json", "user-agent": "shadow-eval/0.1"}
        if self.secret:
            headers["x-shadow-signature"] = sign(self.secret, int(time.time()), body)
        try:
            with httpx.Client(timeout=self.timeout_s, transport=self._transport) as client:
                resp = client.post(self.url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            return Delivery(sink=self.name, ok=False, detail=f"{type(exc).__name__}: {exc}")
        if resp.status_code >= 300:
            return Delivery(sink=self.name, ok=False, detail=f"HTTP {resp.status_code}")
        return Delivery(sink=self.name, ok=True, detail=f"HTTP {resp.status_code}")


class AlertManager:
    def __init__(self, experiment_id: str, sinks: list[AlertSink] | None = None) -> None:
        self.experiment_id = experiment_id
        self.sinks: list[AlertSink] = list(sinks) if sinks is not None else [LogSink()]
        self.alerts: list[ShadowAlert] = []
        self._fired: set[str] = set()

    def raise_alert(
        self,
        state: MonitorState,
        *,
        pair_index: int,
        request_id: str | None,
        traffic_time: datetime | None,
    ) -> ShadowAlert | None:
        cfg = state.config
        if cfg.metric in self._fired:
            return None
        self._fired.add(cfg.metric)
        alert = ShadowAlert(
            id=f"{self.experiment_id}:{cfg.metric}",
            experiment_id=self.experiment_id,
            metric=cfg.metric,
            label=cfg.label,
            severity=cfg.severity,
            kind="regression" if cfg.role in ("primary", "secondary") else "guardrail_breach",
            pair_index=pair_index,
            request_id=request_id,
            raised_at=datetime.now(UTC),
            traffic_time=traffic_time,
            estimate=state.estimate,
            lower=state.lower,
            upper=state.upper,
            e_value_log10=state.e_value_log10,
            alpha=cfg.alpha,
            message=describe(state),
        )
        deliveries = []
        for sink in self.sinks:
            try:
                deliveries.append(sink.send(alert))
            except Exception as exc:  # a sink must never stop the experiment
                deliveries.append(Delivery(sink=sink.name, ok=False, detail=repr(exc)))
        alert = alert.model_copy(update={"deliveries": deliveries})
        self.alerts.append(alert)
        return alert
