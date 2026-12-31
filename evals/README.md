# Agent Eval Platform

A production-grade evaluation platform for AI agents: twelve eval projects on
one shared core, an HTTP API and a shadcn/ui dashboard.

| # | Project | Package |
| --- | --- | --- |
| 01 | [Golden Dataset & Baseline Engine](projects/p01-golden-dataset) | `golden_dataset` |
| 02 | [Step-Level Trajectory Grader](projects/p02-trajectory-grader) | `trajectory_grader` |
| 03 | [Calibrated LLM-as-a-Judge Pipeline](projects/p03-judge-panel) | `judge_panel` |
| 04 | [API Chaos & Mocking Harness](projects/p04-chaos-harness) | `chaos_harness` |
| 05 | [Multi-Turn State & Memory Eval](projects/p05-memory-eval) | `memory_eval` |
| 06 | [CI/CD Regression Gate](projects/p06-regression-gate) | `regression_gate` |
| 07 | [Adversarial Red-Team Fuzzer](projects/p07-redteam-fuzzer) | `redteam_fuzzer` |
| 08 | [Human-Judge Disagreement Miner](projects/p08-disagreement-miner) | `disagreement_miner` |
| 09 | [FinOps Pareto Curve Generator](projects/p09-finops-pareto) | `finops_pareto` |
| 10 | [Shadow Traffic Online Eval](projects/p10-shadow-eval) | `shadow_eval` |
| 11 | [Domain-Specific Execution Sandbox](projects/p11-exec-sandbox) | `exec_sandbox` |
| 12 | [Public Framework Teardown](projects/p12-framework-teardown) | `framework_teardown` |

Each project README is its implementation contract: module layout, metrics and
acceptance criteria. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for
the design and [`docs/ROADMAP.md`](docs/ROADMAP.md) for build order.

## Stack

* **Python 3.12+**, [uv](https://docs.astral.sh/uv/) workspace, Pydantic v2,
  SQLAlchemy 2, NumPy, FastAPI; ruff + mypy (strict) + pytest + Hypothesis.
* **Web:** Next.js 16 (App Router, Cache Components), React 19, Tailwind v4,
  [shadcn/ui](https://ui.shadcn.com) (Radix), TanStack Query, typed
  `openapi-fetch` client generated from the API's OpenAPI document.
* **Models:** Anthropic (Claude) via the official SDK; OpenAI and Google join
  for the multi-vendor judge panel. A deterministic fake provider keeps every
  test and CI run offline.

## Quick start

```sh
cd evals
make install          # uv sync + pnpm install
make check            # lint, typecheck, tests for Python and web
make dev              # API on :8000 and UI on :3000
```

Optional: `cp .env.example .env` and add provider keys to run live evals.
`make seed-demo` writes one clearly labelled demo run so the UI has something
to show before real runs exist.

With Docker: `docker compose up --build` (UI on http://localhost:3000).

## Common tasks

| Command | What it does |
| --- | --- |
| `make test` | Python + web unit tests |
| `make lint` / `make typecheck` | ruff / eslint, mypy / tsc |
| `make contract` | Regenerate the API contract consumed by the UI |
| `uv run <project-cli> info` | e.g. `uv run golden-dataset info` |
