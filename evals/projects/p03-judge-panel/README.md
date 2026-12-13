# Project 03 — Calibrated LLM-as-a-Judge Pipeline

> **Build:** Three frontier-model judges grade outputs, flag disagreements and mitigate verbosity and positional bias.
>
> **Shows:** Turns stochastic LLMs into calibrated proxies for human domain experts.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/judge_panel/
├── rubric.py                    # Versioned rubrics with criteria, anchors and scales; rendered into judge prompts.
├── judges.py                    # Judge wrapper over evalkit providers (3 frontier models, e.g. Claude Opus + two other vendor flagships) using structured output.
├── debias.py                    # Position-bias mitigation (pairwise A/B + B/A swap, inconsistency = tie), verbosity control (length-normalised scoring + length-matched probes), self-preference exclusion.
├── aggregate.py                 # Panel aggregation: majority / mean with confidence, disagreement flagging (score spread, Krippendorff's α per item).
├── calibration.py               # Calibration vs human labels: Cohen's/weighted κ, isotonic/Platt calibration of judge scores, reliability diagrams, ECE.
├── cli.py                       # `judge grade | calibrate | bias-report`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Inter-judge Krippendorff's α
- Judge↔human weighted κ
- Position bias rate (verdict flips under swap)
- Verbosity bias (score slope vs length on length-matched pairs)
- Expected calibration error

## Acceptance criteria

- [ ] Swap-consistency check on every pairwise judgement
- [ ] Disagreements above threshold routed to human review queue
- [ ] Calibrated panel κ vs human ≥ inter-human κ on the reference set

## Interfaces

- **Library:** `import judge_panel` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run judge-panel --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/judge-panel`.
- **UI:** `apps/web` route `/projects/judge-panel`.
