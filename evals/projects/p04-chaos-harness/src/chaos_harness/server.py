"""The mock backend over real HTTP: ``chaos-harness serve``.

Harness runs drive the backend in-process on a virtual clock
(:mod:`chaos_harness.transport`). This module serves the same backend on a
socket, in wall-clock time, so any client (another language's SDK, a
staging build of the agent, ``curl``) can be pointed at a hostile backend:

* latency is a real ``asyncio.sleep``; a hung request really hangs;
* a connection reset is a response cut short: the server promises a body
  (``content-length``) and closes the connection before sending it, which
  every HTTP client reports as a protocol / connection error;
* ``/__chaos/*`` is the admin surface: health, the active plan, the request
  log, and a reset that starts a fresh backend (new carts, new log).
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import parse_qsl

from chaos_harness.backend import HttpRequest, HttpResponse, MockBackend
from chaos_harness.clock import WallClock
from chaos_harness.schedule import FaultPlan

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

ADMIN_PREFIX = "/__chaos"


class ChaosServer:
    """An ASGI application wrapping one :class:`MockBackend` at a time."""

    def __init__(self, plan: FaultPlan, *, seed: int) -> None:
        self.plan = plan
        self.seed = seed
        self._lock = threading.Lock()
        self._generation = 0
        self.backend = self._new_backend()

    def _new_backend(self) -> MockBackend:
        self._generation += 1
        clock = WallClock()
        return MockBackend(
            self.plan, seed=self.seed, clock=clock, scope=f"serve-{self._generation}"
        )

    def reset(self) -> None:
        with self._lock:
            self.backend = self._new_backend()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        path: str = scope["path"]
        method: str = scope["method"]
        if path.startswith(ADMIN_PREFIX):
            await _respond(send, self._admin(method, path[len(ADMIN_PREFIX) :]))
            return
        request = HttpRequest(
            method=method,
            path=path,
            query=dict(parse_qsl(scope.get("query_string", b"").decode())),
            headers={k.decode().lower(): v.decode() for k, v in scope.get("headers", [])},
            body=body,
        )
        backend = self.backend
        delivery = backend.handle(request)
        await asyncio.sleep(delivery.latency_s)
        clock = backend.clock
        if delivery.drop is not None:
            backend.finish(delivery, outcome="reset", t_end=clock.now())
            await _cut_short(send)
            return
        assert delivery.response is not None
        backend.finish(delivery, outcome="response", t_end=clock.now())
        await _respond(send, delivery.response)

    def _admin(self, method: str, route: str) -> HttpResponse:
        if route == "/health" and method == "GET":
            return HttpResponse.json(200, {"status": "ok", "plan": self.plan.id, "seed": self.seed})
        if route == "/plan" and method == "GET":
            return HttpResponse.json(200, self.plan.model_dump(mode="json"))
        if route == "/log" and method == "GET":
            return HttpResponse.json(
                200, {"records": [r.model_dump(mode="json") for r in self.backend.log]}
            )
        if route == "/reset" and method == "POST":
            self.reset()
            return HttpResponse.json(200, {"status": "reset"})
        return HttpResponse.json(404, {"error": "no_route", "message": f"no admin route {route}"})


async def _respond(send: Send, response: HttpResponse) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": response.status,
            "headers": [
                (k.encode(), v.encode())
                for k, v in {**response.headers, "content-length": str(len(response.body))}.items()
            ],
        }
    )
    await send({"type": "http.response.body", "body": response.body})


async def _cut_short(send: Send) -> None:
    """Promise a body, then end the response without it: the client sees a dropped connection."""
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json"), (b"content-length", b"64")],
        }
    )
    await send({"type": "http.response.body", "body": json.dumps({"partial": True}).encode()[:8]})


def serve(plan: FaultPlan, *, seed: int, host: str, port: int) -> None:  # pragma: no cover
    import uvicorn

    uvicorn.run(ChaosServer(plan, seed=seed), host=host, port=port, log_level="warning")
