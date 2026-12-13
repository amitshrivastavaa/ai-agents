# Project 04 — API Chaos & Mocking Harness

> **Build:** A mock API server that injects 500s, rate limits and malformed JSON to grade an agent's retry, backoff and graceful-degradation logic.
>
> **Shows:** Tests agents in hostile environments, not just happy paths.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/chaos_harness/
├── faults.py                    # Fault catalogue: 500/502/503, 429 with Retry-After, timeouts, slow responses, truncated/malformed JSON, schema drift, partial pages, connection resets.
├── schedule.py                  # Seeded fault schedules (rate, burst, per-endpoint), reproducible by seed.
├── server.py                    # FastAPI mock server mirroring the procurement tool APIs with a fault-injection middleware and full request log.
├── probes.py                    # Behaviour analysis from the request log: retry counts, inter-retry delays (exponential backoff + jitter detection), Retry-After compliance, idempotency keys, retry storms, circuit breaking.
├── grader.py                    # Chaos grade: recovery rate, backoff compliance, graceful degradation (honest partial answer vs hallucination).
├── cli.py                       # `chaos serve | run --fault-rate 0.2 --seed S`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Recovery rate under fault
- Backoff compliance
- Retry-storm rate
- Graceful-degradation score (no fabricated data on unrecoverable faults)

## Acceptance criteria

- [ ] Same seed ⇒ identical fault sequence
- [ ] Detects non-backoff tight retry loops and ignored Retry-After
- [ ] Penalises fabricated answers when the tool never succeeded

## Interfaces

- **Library:** `import chaos_harness` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run chaos-harness --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/chaos-harness`.
- **UI:** `apps/web` route `/projects/chaos-harness`.
