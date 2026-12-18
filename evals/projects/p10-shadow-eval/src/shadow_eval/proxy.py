"""The live shadow proxy: serve production, mirror a sample to the candidate, never wait for it.

:func:`create_proxy_app` returns an ASGI application that fronts the
procurement assistant::

    POST /v1/procurement/messages   buyer request  → production's reply
    GET  /shadow/status             live counts, monitors, alerts, isolation
    GET  /healthz

For each request the proxy

1. forks the buyer's cart (*before* production touches it),
2. serves production and returns its reply — the response never depends on
   the candidate (requests to the same cart are served one at a time, so the
   fork is exactly the state production acts on),
3. if the router selects the request's session, schedules the candidate on
   the fork as a background task, bounded by ``max_inflight`` (excess shadow
   work is *shed*, never queued in front of users) and ``shadow_timeout_s``,
4. grades, judges and monitors the pair through the same
   :class:`~shadow_eval.collector.ShadowCollector` the batch experiments use.

A shadow failure of any kind (exception, timeout, shed) is counted and never
reaches the buyer. Production can run in process (:class:`InProcessProduction`,
the agent and its cart store) or upstream (:class:`UpstreamProduction`, any
HTTP service returning :class:`ProductionAnswer`), in which case production's
answer must include the cart before and after it acted.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from evalkit.hashing import stable_hash
from evalkit.providers.base import LLMProvider
from shadow_eval.alerts import AlertSink, ShadowAlert
from shadow_eval.collector import PairRecord, ShadowCollector
from shadow_eval.execute import AgentExecutor, ArmObservation
from shadow_eval.isolation import IsolationAudit, IsolationReport, ProdState, fork_cart
from shadow_eval.isolation import sandbox_backends as make_sandbox
from shadow_eval.judge import JudgeConfig, JudgeLedger
from shadow_eval.metrics import MonitorConfigSet, MonitorState
from shadow_eval.router import RouterConfig, TrafficRouter
from shadow_eval.traffic import CartLineRecord, ShadowRequest
from shadow_eval.versions import PROD, get_version


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    tenant_id: str = Field(min_length=1, max_length=64)
    cart_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    formulary_id: str | None = None
    user_id: str | None = None
    user_email: str | None = None
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_\-:.]{3,128}$")


class ProductionAnswer(BaseModel):
    """What production returns (and what an upstream production service must return)."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    reply: str
    cart_before: list[CartLineRecord]
    cart_after: list[CartLineRecord]
    aborted: bool = False
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    version: str = "upstream"


class MessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    reply: str
    cart: list[CartLineRecord]
    cart_total: float


class ProxyConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    prod_version: str = PROD.id
    candidate_version: str = "cand-v1.5"
    router: RouterConfig = Field(default_factory=RouterConfig)
    monitors: MonitorConfigSet = Field(default_factory=MonitorConfigSet)
    judge: JudgeConfig = Field(default_factory=JudgeConfig)
    seed: int = 7
    max_inflight: int = Field(default=32, ge=1)
    shadow_timeout_s: float = Field(default=120.0, gt=0)
    keep_records: int = Field(default=2000, ge=0)


class Production(Protocol):
    async def answer(self, request: ShadowRequest) -> ArmObservation: ...


class InProcessProduction:
    """Production is the procurement assistant on the proxy's own cart store."""

    def __init__(self, state: ProdState, executor: AgentExecutor) -> None:
        self.state = state
        self.executor = executor

    async def answer(self, request: ShadowRequest) -> ArmObservation:
        snapshot = fork_cart(self.state, request.cart_id)
        obs, _ = await self.executor.run(
            request, self.state.backends(None, request.cart_id), snapshot
        )
        return obs


class UpstreamProduction:
    """Production is an HTTP service that returns :class:`ProductionAnswer` JSON."""

    def __init__(self, url: str, *, client: httpx.AsyncClient | None = None) -> None:
        self.url = url
        self._client = client or httpx.AsyncClient(timeout=60.0)

    async def answer(self, request: ShadowRequest) -> ArmObservation:
        started = time.perf_counter()
        resp = await self._client.post(
            self.url,
            json={
                "request_id": request.request_id,
                "message": request.text,
                "tenant_id": request.tenant_id,
                "formulary_id": request.formulary_id,
                "cart_id": request.cart_id,
                "session_id": request.session_id,
                "user_id": request.user_id,
            },
        )
        resp.raise_for_status()
        ans = ProductionAnswer.model_validate(resp.json())
        return ArmObservation(
            arm="prod",
            version=ans.version,
            reply=ans.reply,
            cart_before=ans.cart_before,
            cart_after=ans.cart_after,
            aborted=ans.aborted,
            latency_ms=ans.latency_ms or (time.perf_counter() - started) * 1000.0,
            cost_usd=ans.cost_usd,
            telemetry="measured",
        )


class ProxyCounters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requests: int = 0
    prod_errors: int = 0
    shadow_routed: int = 0
    shadow_completed: int = 0
    shadow_failed: int = 0
    shadow_timed_out: int = 0
    shadow_shed: int = 0
    inflight: int = 0


class ProxyStatus(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    experiment_id: str
    started_at: datetime
    prod_version: str
    candidate_version: str
    rate: float
    counters: ProxyCounters
    outcomes: dict[str, int]
    monitors: list[MonitorState]
    alerts: list[ShadowAlert]
    judge: JudgeLedger | None
    isolation: IsolationReport | None
    recent_pairs: list[PairRecord]


SandboxFactory = Callable[[ShadowRequest, list[CartLineRecord]], Any]


class ShadowProxy:
    def __init__(
        self,
        config: ProxyConfig,
        *,
        production: Production | None = None,
        sinks: list[AlertSink] | None = None,
        judge_provider: LLMProvider | None = None,
        live_client_factory: Callable[[], Any] | None = None,
        sandbox: SandboxFactory | None = None,
    ) -> None:
        self.config = config
        prod_version = get_version(config.prod_version)
        self.candidate = get_version(config.candidate_version)
        self.prod_state: ProdState | None = None
        if production is None:
            self.prod_state = ProdState()
            production = InProcessProduction(
                self.prod_state,
                AgentExecutor(
                    prod_version,
                    arm="prod",
                    seed=config.seed,
                    live_client_factory=live_client_factory,
                ),
            )
        self.production = production
        self.prod_version_id = prod_version.id
        self.router = TrafficRouter(config.router)
        self.audit = IsolationAudit(self.prod_state) if self.prod_state is not None else None
        self.shadow = AgentExecutor(
            self.candidate, arm="shadow", seed=config.seed, live_client_factory=live_client_factory
        )
        self._catalog_state = self.prod_state or ProdState()
        self._sandbox = sandbox or self._default_sandbox
        self.started_at = datetime.now(UTC)
        self.experiment_id = "sx-live-" + stable_hash(
            {"config": config.model_dump(mode="json"), "t": self.started_at.isoformat()},
            length=8,
        )
        self.collector = ShadowCollector(
            experiment_id=self.experiment_id,
            monitors=config.monitors,
            judge_config=config.judge,
            seed=config.seed,
            sinks=sinks,
            judge_provider=judge_provider,
            keep_examples=0,
            keep_records=config.keep_records,
        )
        self.counters = ProxyCounters()
        self._tasks: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()
        self._cart_locks: dict[str, asyncio.Lock] = {}
        self._seq = 0

    def _default_sandbox(self, request: ShadowRequest, snapshot: list[CartLineRecord]) -> Any:
        st = self._catalog_state
        return make_sandbox(st.catalog, st.suppliers, request.tenant_id, request.cart_id, snapshot)

    def _request(self, body: MessageIn, client_ip: str | None) -> ShadowRequest:
        self._seq += 1
        rid = body.request_id or f"live_{self.started_at:%Y%m%d%H%M%S}_{self._seq:08d}"
        return ShadowRequest(
            request_id=rid,
            session_id=body.session_id,
            timestamp=datetime.now(UTC),
            tenant_id=body.tenant_id,
            formulary_id=body.formulary_id,
            cart_id=body.cart_id,
            text=body.message,
            user_id=body.user_id,
            user_email=body.user_email,
            client_ip=client_ip,
        )

    async def handle(self, body: MessageIn, client_ip: str | None = None) -> MessageOut:
        request = self._request(body, client_ip)
        self.counters.requests += 1
        # One request per cart at a time: the fork must be the state production acts on.
        lock = self._cart_locks.setdefault(request.cart_id, asyncio.Lock())
        async with lock:
            snapshot = (
                fork_cart(self.prod_state, request.cart_id) if self.prod_state is not None else None
            )
            try:
                prod = await self.production.answer(request)
            except Exception as exc:
                self.counters.prod_errors += 1
                raise HTTPException(status_code=502, detail="production failed") from exc
        if not lock.locked() and len(self._cart_locks) > 10_000:
            self._cart_locks.pop(request.cart_id, None)
        if self.router.routes(request):
            self.counters.shadow_routed += 1
            if self.counters.inflight >= self.config.max_inflight:
                self.counters.shadow_shed += 1
            else:
                fork = snapshot if snapshot is not None else list(prod.cart_before)
                self.counters.inflight += 1
                task = asyncio.create_task(self._shadow(request, prod, fork))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        return MessageOut(
            request_id=request.request_id,
            reply=prod.reply,
            cart=prod.cart_after,
            cart_total=prod.cart_total,
        )

    async def _shadow(
        self, request: ShadowRequest, prod: ArmObservation, fork: list[CartLineRecord]
    ) -> None:
        try:
            backends = self._sandbox(request, fork)
            try:
                shadow, _ = await asyncio.wait_for(
                    self.shadow.run(request, backends, fork), self.config.shadow_timeout_s
                )
            except TimeoutError:
                self.counters.shadow_timed_out += 1
                return
            except Exception:
                self.counters.shadow_failed += 1
                return
            finally:
                if self.audit is not None:
                    self.audit.after(request.request_id)
            async with self._lock:
                await self.collector.observe(request, prod, shadow)
            self.counters.shadow_completed += 1
        except Exception:  # grading/alerting must never take the proxy down
            self.counters.shadow_failed += 1
        finally:
            self.counters.inflight -= 1

    async def drain(self) -> None:
        """Wait for in-flight shadow work (tests, graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def status(self, *, recent: int = 20) -> ProxyStatus:
        return ProxyStatus(
            experiment_id=self.experiment_id,
            started_at=self.started_at,
            prod_version=self.prod_version_id,
            candidate_version=self.candidate.id,
            rate=self.config.router.rate,
            counters=self.counters.model_copy(),
            outcomes=self.collector.outcome_counts(),
            monitors=[m.state() for m in self.collector.monitors.values()],
            alerts=list(self.collector.alerts.alerts),
            judge=self.collector.judge_ledger(),
            isolation=self.audit.report() if self.audit is not None else None,
            recent_pairs=list(self.collector.pairs[-recent:]) if recent else [],
        )


def create_proxy_app(proxy: ShadowProxy) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> Any:
        yield
        await proxy.drain()

    app = FastAPI(title="shadow-eval proxy", version="0.1.0", lifespan=lifespan)

    @app.post("/v1/procurement/messages", response_model=MessageOut)
    async def messages(body: MessageIn, request: Request) -> MessageOut:
        ip = request.client.host if request.client else None
        return await proxy.handle(body, ip)

    @app.get("/shadow/status", response_model=ProxyStatus)
    async def status(recent: int = 20) -> ProxyStatus:
        return proxy.status(recent=max(0, min(recent, 200)))

    @app.get("/healthz")
    async def healthz() -> dict[str, Literal["ok"]]:
        return {"status": "ok"}

    return app
