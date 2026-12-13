# Architecture

This document is the engineering contract for the Agent Eval Platform. Every
project in `projects/` is built against it.

## Goals

1. **Measurement, not demos.** Every score is an estimate with an interval
   (Wilson for pass rates, bootstrap for continuous metrics). Comparisons
   between agent versions are paired tests on identical cases.
2. **Deterministic by default.** Same dataset + config + seed ⇒ byte-identical
   artefacts. All randomness flows from `Settings.global_seed` through
   `evalkit.hashing.derive_seed(seed, *namespace)`, so adding a consumer never
   perturbs existing streams.
3. **Offline-first.** Every project's test suite and CI run without API keys
   or network, using `FakeProvider` and recorded tool results. Live-provider
   tests are marked `@pytest.mark.live` and run on demand.
4. **One vocabulary.** All projects exchange the contracts in
   `evalkit.schemas`; no project defines its own case, trajectory or grade
   type.

## Layout

```
evals/
├── packages/evalkit/        # shared core (the only cross-project dependency)
│   └── src/evalkit/
│       ├── schemas/         # data contracts: EvalCase, Dataset, Trajectory, Grade, EvalRun
│       ├── providers/       # LLMProvider interface, Anthropic adapter, FakeProvider, price book
│       ├── sut/             # AgentUnderTest protocol + TrajectoryRecorder
│       ├── storage/         # SQLAlchemy run/result store (SQLite → Postgres)
│       ├── stats/           # Wilson, bootstrap, McNemar, paired bootstrap, summaries
│       ├── hashing.py       # canonical JSON, content hashes, seed derivation
│       ├── registry.py      # catalogue of the 12 projects (single source of truth)
│       └── config.py        # env-driven settings (EVALKIT_*)
├── projects/pNN-<slug>/     # one installable package per eval project
├── apps/api/                # FastAPI service: exposes registry, runs, project endpoints
├── apps/web/                # Next.js + shadcn/ui dashboard
├── docs/                    # this file, methodology notes, ADRs
└── data/                    # local artefacts (git-ignored): SQLite DB, datasets, reports
```

### Dependency rules

```
apps/web ──HTTP──▶ apps/api ──▶ projects/* ──▶ packages/evalkit
```

* `evalkit` depends on nothing in this repo.
* A project depends only on `evalkit` (and third-party libraries). Projects
  never import each other; shared logic moves down into `evalkit`.
  Exception by design: a project may *consume artefacts* (files) produced by
  another (e.g. Project 6 replays trajectories captured by Project 2).
* `apps/api` composes projects; it contains transport code only.
* `apps/web` talks to the API over HTTP and never imports Python.

## Core contracts

| Contract | Purpose |
| --- | --- |
| `EvalCase` | One graded question: `input`, `context`, `expected` oracle, `strata`, `split`, `provenance`. |
| `Dataset` | Versioned, content-addressed collection of cases (`fingerprint` is order-independent). |
| `Trajectory` | Ordered typed steps — messages, tool calls/results, state mutations, errors — plus final output and final state. |
| `Grade` | Verdict (`pass`/`fail`/`error`/`skip`), normalised score, metrics and step-located `Finding`s. |
| `EvalRun` | One suite execution: agent identity, config hash, seed, dataset fingerprint, git SHA, `RunSummary` with intervals. |

Contracts are frozen, strict (`extra="forbid"`) Pydantic models stamped with
`SCHEMA_VERSION`. A breaking change bumps the major version and ships a
migration.

`Verdict.ERROR` means the *harness* failed (provider outage, sandbox crash).
Errors are excluded from the pass-rate denominator and reported separately so
a flaky harness can never inflate a score.

## Agents under test

Adapters implement `evalkit.sut.AgentUnderTest` and emit trajectories through
`TrajectoryRecorder`, which guarantees contiguous step indices and matched
call/result ids. Harnesses interpose on tools through
`RunContext.tool_overrides` — that's how the chaos harness injects faults and
the sandbox redirects execution — without modifying the agent.

The first adapters wrap this repository's own procurement agents
(`agents/compliance_checker`, `agents/procurement_assistant`, …), which gives
the platform a realistic, tool-using system under test from day one.

## Model providers

`LLMProvider.complete(CompletionRequest) → CompletionResponse` is the single
call path for agents, judges, attackers and rubric drafters. It measures
latency, prices usage from `evalkit.providers.pricing` and parses structured
output.

* **Anthropic** (`claude-*`): official SDK; structured output via
  `output_config.format`; depth via `output_config.effort`; server-side
  refusal fallback enabled by default, disabled for red-team runs so a
  refusal is recorded as a defence.
* **Fake** (`fake-*`): deterministic scripted responses for tests and CI.
* **OpenAI / Google**: added with Project 3 (multi-vendor judge panel) behind
  the same interface, as optional extras (`evalkit[openai]`, `evalkit[google]`).

## Storage

`RunStore` keeps indexed columns (ids, status, pass rate, timestamps) for
querying and the full validated contract as JSON. SQLite (WAL, foreign keys
on) by default; set `EVALKIT_DATABASE_URL` for Postgres. Alembic migrations
are introduced when the first long-lived deployment exists.

## API ↔ UI contract

`python -m evals_api.export_contract` writes `openapi.json` and
`projects.json` into `apps/web/src/lib/api/generated/`; `pnpm gen:types`
generates TypeScript types from the OpenAPI document. CI regenerates both and
fails on drift, so a backend change that breaks the UI fails the build.

The UI proxies `/api/v1/*` to the API (`EVALS_API_URL`) via a Next.js
rewrite, so the browser stays same-origin.

## Quality bar (enforced in CI)

* Python: `ruff check`, `ruff format --check`, `mypy --strict`, `pytest`
  (with Hypothesis property tests where invariants exist).
* Web: `eslint --max-warnings=0`, `tsc --noEmit`, `prettier --check`,
  `vitest`, `next build`.
* Contract drift check (above).
