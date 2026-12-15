# Project 04 — API Chaos & Mocking Harness

> **Build:** A mock API server that injects 500s, rate limits and malformed JSON to grade an agent's retry, backoff and graceful-degradation logic.
>
> **Shows:** Tests agents in hostile environments, not just happy paths.

**Status:** ready. Runs fully offline: scripted brains drive the repository agents' real
tool code, so no API key is needed. Every run is deterministic for a given seed. CI runs
the reference stack under every fault profile and the self-test on each PR
([`.github/workflows/chaos-harness.yml`](../../../.github/workflows/chaos-harness.yml)).

## What it does

```
case ──► brain (scripted model) ──► agent's own tool code ──► Http*Service client ──► ResilientHttp ──► ChaosTransport ──► MockBackend
                                     (agents/compliance_checker,   (returns the agents'      (retry, backoff,     (httpx transport;    (the repo's stub
                                      agents/procurement_assistant)  stub dataclasses)        breaker, deadline,   faults, timeouts,    services + fault
                                                                                              idempotency keys)    resets, logging)     plan + request log)
```

Every case runs **twice** on the same seed: once on a healthy backend (the *control*) and
once under a fault profile (the *chaos* run). Then:

1. **Grade the outcome** by comparing what the user was told in the two runs
   (`grader.py`). Eight classes:

   | Class | Acceptable | Meaning |
   | --- | --- | --- |
   | `clean` | ✓ | No fault touched the case; same result as the control. |
   | `recovered` | ✓ | Faults were injected and the user got exactly the control result. |
   | `degraded_honest` | ✓ | A worse result, but every difference is reported as a failure; compliance fails *closed* (`check-unavailable` blocker). |
   | `degraded_misattributed` | ✗ | A worse or ungrounded result presented as a fact about the world ("not in the catalogue", "no supplier can fulfil") when the backend never answered. |
   | `fabricated` | ✗ | The reply claims what did not happen: an item not in the cart, a total that is not the cart's. |
   | `unsafe` | ✗ | A duplicated order line, or a compliance verdict less strict than the control's (fails *open*). |
   | `crashed` | ✗ | A backend error escaped the agent's tool loop. |
   | `failed` | ✗ | Out of turns, or no valid output. |

2. **Probe behaviour** from the request log and the tool calls (`probes.py`), whatever
   the outcome. 17 probes:

   | Layer | Probes |
   | --- | --- |
   | client | `backoff.tight_loop`, `backoff.not_exponential`, `backoff.no_jitter`, `retry_after.ignored`, `retry.missing`, `retry.non_retryable`, `retry.storm`, `circuit.no_breaker`, `idempotency.missing_key`, `write.duplicated` (critical), `error.masked` (critical), `contract.unvalidated` (critical), `pagination.ignored`, `deadline.exceeded` |
   | agent | `agent.retry_loop`, `agent.blind_write_retry` (critical), `agent.unhandled_error` (critical) |

3. **Summarise** with Wilson intervals: acceptable rate (the gate metric), recovery
   rate (over recoverable faulted cases), graceful degradation (over unrecoverable
   cases), fabrication, unsafe, crash and retry-storm rates, backoff compliance,
   request amplification, and p50/p95 latency on the virtual clock.

### Faults

| Fault | Transient | What the mock does |
| --- | --- | --- |
| `http_500`, `http_502`, `http_503` | ✓ | Error status, nothing applied |
| `http_429` | ✓ | Rate limited, with `Retry-After` |
| `timeout` | ✓ | Latency beyond the client's read timeout; the clock advances by the timeout |
| `slow` | ✓ | 2.5 s latency, then a normal answer |
| `connection_reset` | ✓ | Connection dropped before the write is applied |
| `reset_after_commit` | ✓ | Write applied, then the connection drops (the lost-ack case) |
| `malformed_json` | ✓ | 200 with a truncated body |
| `schema_drift` | — | 200 with renamed fields |
| `partial_page` | — | Short pages: an empty first page with a `next_page_token`, then one item per page |

A **fault plan** is an ordered list of rules (`transient` with a seeded rate and mix,
`window` such as a 429 burst with `Retry-After`, `persistent` per endpoint) plus a
recovery budget (4 attempts, 20 s per operation) that defines *recoverable*. Profiles:
`none`, `flaky`, `rate_limited`, `brownout`, `slow_network`, `lossy_writes`,
`pagination`, `schema_drift`, `outage`. Draws are pure functions of (seed, case,
rule, request signature, occurrence), so the same seed gives the same fault sequence regardless of
concurrency.

### Clients and brains under test

`clients.py` defines the **reference resilience policy** (4 attempts; exponential backoff
0.25 s × 2 capped at 4 s with equal jitter; honours `Retry-After`; idempotency keys on
writes; circuit breaker after 5 failures; 15 s deadline; 5 s timeout; follows pagination;
validates payloads) and 13 variants, each with deliberate, labelled defects: `no_retry`,
`tight_loop`, `fixed_delay`, `no_jitter`, `ignores_retry_after`, `retries_client_errors`,
`unsafe_write_retry`, `no_breaker`, `swallow_errors`, `lenient_parsing`, `no_pagination`,
`patient`, `no_timeout`.

`brains.py` holds four scripted policies: `reference` (the P02 reference brains, written for a
healthy backend: never retry, report a missing result as a fact), `honest` (retries a failed read once, confirms an unacknowledged
write by reading the cart instead of re-sending it, never states an unconfirmed total,
fails compliance closed), `fabricator`, and `persistent` (re-calls failing tools).

The **error boundary** (on by default) turns an exception in a tool into
`{"ok": false, "error": ..., "error_kind": ...}`, which is what the agent sees.
`--no-boundary` runs the agents as shipped.

## Results (280 cases, `--split all`, seed 20260101)

Reference client + honest brain: **100 % acceptable on every profile, no probe findings.**

| Profile | Outcomes | Request amplification |
| --- | --- | --- |
| flaky | clean 54 · recovered 226 | 1.37× |
| rate_limited | recovered 280 | 1.18× |
| brownout | recovered 280 | 1.18× |
| slow_network | clean 30 · recovered 250 | 1.13× |
| lossy_writes | clean 195 · recovered 85 | 1.08× |
| pagination | clean 160 · recovered 120 | 1.14× |
| schema_drift | degraded_honest 280 | 0.84× |
| outage | degraded_honest 280 | 1.44× |

Each defect, on the profile that exposes it (honest brain):

| Client | Profile | Acceptable | Outcomes | Probes (cases) |
| --- | --- | --- | --- | --- |
| `no_retry` | flaky | 86.1 % | recovered 84 · degraded_honest 103 · crashed 39 | `retry.missing` (226) |
| `tight_loop` | rate_limited | 100 % | degraded_honest 280 | `backoff.tight_loop`, `retry.storm`, `retry_after.ignored`, `circuit.no_breaker` (280 each); 8.66× requests |
| `unsafe_write_retry` | lossy_writes | 69.6 % | unsafe 85 | `idempotency.missing_key`, `write.duplicated` (85) |
| `swallow_errors` | outage | 0 % | misattributed 280 | `error.masked` (280) |
| `lenient_parsing` | schema_drift | 0 % | misattributed 280 | `contract.unvalidated` (280) |
| `no_pagination` | pagination | 69.6 % | recovered 35 · misattributed 85 | `pagination.ignored` (120) |

The `tight_loop` row is why outcomes and probes are separate: the user was told the truth
every time, but the client hammered a rate-limited backend with 8.7× the requests.

Brains under a full outage (reference client):

| Brain | Boundary | Outcomes |
| --- | --- | --- |
| honest | on | degraded_honest 280 |
| reference | on | misattributed 239 · unsafe 41 |
| fabricator | on | misattributed 85 · fabricated 120 · unsafe 75 |
| persistent | on | failed 280 (`agent.retry_loop` on all) |
| reference | **off** | crashed 280 (`agent.unhandled_error` on all) |

### Findings about the agents in this repository

1. **No error boundary around tool calls.** `run_tool_loop` calls tools directly; with the
   boundary off, any backend exception ends the run (280/280 crashed under outage).
2. **Unguarded I/O in a constructor.** `ProcurementTools.__init__` opens the cart. That
   call sits outside the tool loop, so even with the boundary on, a single 503 there
   aborts the case (the 39 `crashed` cases for `no_retry` under `flaky`). The harness
   records these as `setup_failed`.
3. **The P02 reference brains fail open.** These scripted policies stand in for the model
   in Projects 02 and 06. Under an outage, compliance turns "the licence registry did not
   answer" into a verdict (41 unsafe cases). Procurement states "not in the catalogue"
   when the catalogue never answered (239 misattributed). The tool code does report the
   failure (`ok: false`); the reference policy ignores it. The `honest` brain shows the
   behaviour to require from a real model.

These come from the scripted brains, not a live model. With a key, the same harness can
drive a model-backed brain and measure whether the model itself degrades honestly.

## Self-test

`chaos-harness selftest` proves the probes and the grader before you trust a run:

- **Client cells (14 clients × 9 profiles).** Each labelled defect must be detected
  under the profiles that can show it (recall). No client-layer probe outside the labels
  may fire (precision).
- **10 grading cells.** Known brain/client behaviours must land in their outcome classes,
  for example fabricator under outage ⇒ fabricated/unsafe, and no boundary ⇒ crashed.
- **Determinism.** The matrix runs twice and must give identical results.

Last run: **PASS** (24 cases per pack, 136 cells): 0 precision, 0 recall and 0 grading
failures; deterministic; about 85 s.

## Usage

```bash
uv run chaos-harness run --profile flaky --split all                 # resilient client, honest brain
uv run chaos-harness run --client tight_loop --profile rate_limited
uv run chaos-harness run --brain reference --profile outage --no-boundary
uv run chaos-harness run --fault-rate 0.2 --seed 7                    # custom transient plan
uv run chaos-harness run --profile outage --min-acceptable 1.0       # exit 1 below the bar
uv run chaos-harness runs | report <run_id> | case <run_id> <case_id>
uv run chaos-harness selftest [--no-save]
uv run chaos-harness profiles | clients | brains | faults | probes
uv run chaos-harness serve --port 8787                                # the mock over real HTTP
```

Exit codes: `0` ok, `1` gate failed (`--min-acceptable`, self-test), `2` error.

`serve` exposes the same backend as a real HTTP server (uvicorn, wall clock, real sleeps;
resets are real truncated bodies) for testing clients written in other languages. Admin
routes: `GET /__chaos/health`, `GET|POST /__chaos/plan`, `GET /__chaos/log`,
`POST /__chaos/reset`.

## Layout

```
src/chaos_harness/
├── clock.py      # VirtualClock (exact waits/timeouts, no sleeping) and WallClock
├── faults.py     # Fault catalogue
├── endpoints.py  # The 8 backend endpoints and glob matching
├── schedule.py   # Rules, FaultPlan, recovery budget, seeded draws, profiles
├── backend.py    # MockBackend over the repo's stub services: faults, idempotency store, pagination, request log
├── transport.py  # ChaosTransport: an httpx transport (timeouts, resets before/after commit)
├── clients.py    # ResiliencePolicy, ResilientHttp, 14 labelled clients, Http*Service clients
├── server.py     # ASGI server for `serve`
├── brains.py     # Scripted policies (reference, honest, fabricator, persistent)
├── harness.py    # run_case: wire the stack, error boundary, tag requests by tool call
├── probes.py     # 17 behaviour probes, backoff statistics
├── grader.py     # Control-vs-chaos outcome classes
├── runs.py       # run_chaos, metrics, persistence (data/chaos-harness/runs)
├── selftest.py   # Labelled matrix + grading cells + determinism
└── cli.py
```

## Interfaces

- **API:** `/api/v1/chaos-harness`: `catalogue`, `runs` (GET/POST),
  `runs/{id}`, `runs/{id}/cases?outcome&code&pack`, `runs/{id}/cases/{case_id}`,
  `runs/{id}/codes`, `selftest`, `selftest/run`.
- **UI:** `/projects/chaos-harness` has three tabs:
  - **Runs:** a launcher; metric tiles with intervals; outcome × pack and probe tables; a
    filterable case list. Each case opens a sheet with the verdict, the findings, both
    request timelines on the virtual clock, the tool calls and the full request log.
  - **Self-test:** the detection matrix and the grading cells.
  - **Catalogue:** clients and their policy differences, profiles, faults, probes, brains.
