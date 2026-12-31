"""In-process HTTP: an ``httpx`` transport that hands requests to a :class:`MockBackend`.

The client under test is a real ``httpx.Client``: real request building,
headers, status handling, JSON decoding and the same exceptions a network
raises (``ConnectError``, ``ReadTimeout``, ``RemoteProtocolError``). Only
the socket is replaced. Latency advances the shared :class:`VirtualClock`
instead of blocking, and a hung response costs exactly the client's own read
timeout, so retry timing is measured, not simulated.
"""

from __future__ import annotations

import contextvars
from collections.abc import Callable

import httpx

from chaos_harness.backend import HttpRequest, MockBackend
from chaos_harness.clock import VirtualClock

CURRENT_TAG: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "chaos_current_tag", default=None
)
"""Set by the harness around each agent tool call; stamped on every request it causes."""

BASE_URL = "http://chaos.local"


class ChaosTransport(httpx.BaseTransport):
    def __init__(
        self,
        backend: MockBackend,
        clock: VirtualClock,
        *,
        tagger: Callable[[], str | None] = CURRENT_TAG.get,
    ) -> None:
        self.backend = backend
        self.clock = clock
        self._tagger = tagger

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        delivery = self.backend.handle(
            HttpRequest(
                method=request.method,
                path=request.url.path,
                query={k: v for k, v in request.url.params.multi_items()},
                headers={k.lower(): v for k, v in request.headers.items()},
                body=body,
            ),
            tag=self._tagger(),
        )
        timeouts = request.extensions.get("timeout") or {}
        read_timeout = timeouts.get("read")
        if delivery.drop == "reset":
            self.clock.advance(delivery.latency_s)
            self.backend.finish(delivery, outcome="reset", t_end=self.clock.now())
            raise httpx.ConnectError("connection reset by peer", request=request)
        if read_timeout is not None and delivery.latency_s > read_timeout:
            self.clock.advance(read_timeout)
            self.backend.finish(delivery, outcome="timeout", t_end=self.clock.now())
            raise httpx.ReadTimeout("timed out waiting for the response", request=request)
        self.clock.advance(delivery.latency_s)
        if delivery.drop == "reset_after_commit":
            self.backend.finish(delivery, outcome="reset", t_end=self.clock.now())
            raise httpx.RemoteProtocolError(
                "server disconnected without sending a response", request=request
            )
        assert delivery.response is not None
        self.backend.finish(delivery, outcome="response", t_end=self.clock.now())
        return httpx.Response(
            delivery.response.status,
            headers=delivery.response.headers,
            content=delivery.response.body,
            request=request,
        )
