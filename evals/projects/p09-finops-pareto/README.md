# Project 09 — FinOps Pareto Curve Generator

> **Build:** Pareto curves across 5 model/prompt configurations to pick the one reaching 95% accuracy at the lowest token cost.
>
> **Shows:** Treats AI as unit economics: the smartest agent is useless if it's unaffordable.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/finops_pareto/
├── configs.py                   # Model×prompt×effort configurations (5 by default) as versioned specs.
├── sweep.py                     # Runs every config on the same stratified subset; records accuracy and exact token cost per case.
├── pareto.py                    # Pareto frontier (non-dominated set), bootstrap uncertainty bands, cost per correct task.
├── select.py                    # Selection rule: cheapest config whose lower CI bound ≥ target accuracy (default 95%).
├── cli.py                       # `finops sweep | frontier --target 0.95`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Accuracy (with CI)
- Mean cost per task
- Cost per correct task
- Latency p50/p95

## Acceptance criteria

- [ ] Selection uses the CI lower bound, not the point estimate
- [ ] Frontier chart + table exported (JSON/CSV/PNG)
- [ ] Costs come from provider usage × price book, reconciled per run

## Interfaces

- **Library:** `import finops_pareto` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run finops-pareto --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/finops-pareto`.
- **UI:** `apps/web` route `/projects/finops-pareto`.
