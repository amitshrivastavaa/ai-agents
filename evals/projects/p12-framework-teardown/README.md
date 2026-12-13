# Project 12 — Public Framework Teardown

> **Build:** A reproducible eval suite exposing hidden failure modes and context-drift flaws of a popular open-source agent framework, with full methodology.
>
> **Shows:** Scientific rigour to find the truth and the communication to prove it.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/framework_teardown/
├── harness.py                   # Framework-agnostic harness that runs the same tasks through the framework under study and a minimal reference loop on the same model.
├── probes/                      # Failure-mode probes: context drift over long runs, silent tool-error swallowing, state loss across steps, retry amplification, prompt-template leakage.
├── analysis.py                  # Pre-registered hypotheses, effect sizes, multiple-comparison correction (Holm), reproducibility across seeds.
├── report/                      # Publication-ready report (methodology, threats to validity, raw data) generated from results.
├── cli.py                       # `teardown run | report`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Failure-mode prevalence vs reference loop
- Context-drift slope
- Reproducibility across seeds/versions

## Acceptance criteria

- [ ] Pre-registered methodology committed before results
- [ ] Every claim links to raw, replayable trajectories
- [ ] One command reproduces all figures

## Interfaces

- **Library:** `import framework_teardown` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run framework-teardown --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/framework-teardown`.
- **UI:** `apps/web` route `/projects/framework-teardown`.
