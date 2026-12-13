# Project 06 — CI/CD Regression Gate

> **Build:** A GitHub Action that replays golden trajectories on every PR and blocks the merge if tool-call accuracy drops by more than 2%.
>
> **Shows:** Treats evals as deployment gates that stop silent regressions.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/regression_gate/
├── golden.py                    # Golden trajectory store (versioned, content-addressed) captured from approved runs.
├── replay.py                    # Replays golden cases against the PR build; deterministic tool stubs from recorded results.
├── compare.py                   # Tool-call accuracy vs baseline, paired McNemar + bootstrap CI, flake control (k reruns, majority).
├── gate.py                      # Gate policy: block if accuracy drop > 2 pp (configurable) AND statistically significant, or any critical-case regression.
├── report.py                    # Markdown PR comment + JUnit XML + JSON artefact.
├── cli.py                       # `gate capture | check --baseline main --threshold 0.02`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Tool-call accuracy (candidate vs baseline)
- Δ with 95% CI and p-value
- Per-case regressions/improvements

## Acceptance criteria

- [ ] GitHub Action fails the check (non-zero exit) on a >2% regression
- [ ] Posts a diff report as PR comment / job summary
- [ ] Runs offline in CI with recorded tool results (no API key required)

## Interfaces

- **Library:** `import regression_gate` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run regression-gate --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/regression-gate`.
- **UI:** `apps/web` route `/projects/regression-gate`.
