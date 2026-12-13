# Project 10 — Shadow Traffic Online Eval

> **Build:** Routes 5% of live traffic to a candidate agent, silently grades both trajectories and alerts on negative deviations.
>
> **Shows:** Offline evals are proxies; online telemetry is the source of truth.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/shadow_eval/
├── router.py                    # Deterministic hash-based traffic splitter (5% default) with sticky assignment, PII-safe mirroring, side-effect isolation (shadow writes go to a sandbox).
├── collector.py                 # Captures paired (prod, shadow) trajectories.
├── online_grader.py             # Silent grading: programmatic checks + judge sampling under a cost budget.
├── sequential.py                # Always-valid sequential tests (mSPRT / confidence sequences) so peeking does not inflate false alarms.
├── alerts.py                    # Alerting on negative deviations (webhook/Slack/log), with guardrail metrics (latency, cost, error rate).
├── cli.py                       # `shadow simulate --traffic 10000 --rate 0.05`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Shadow vs prod win/loss/tie
- Always-valid p-value / confidence sequence
- Guardrail deltas (latency, cost, errors)

## Acceptance criteria

- [ ] Shadow side effects never reach production state (tested)
- [ ] False-alarm rate ≤ α under A/A simulation
- [ ] Detects an injected 3% regression within the simulated budget

## Interfaces

- **Library:** `import shadow_eval` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run shadow-eval --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/shadow-eval`.
- **UI:** `apps/web` route `/projects/shadow-eval`.
