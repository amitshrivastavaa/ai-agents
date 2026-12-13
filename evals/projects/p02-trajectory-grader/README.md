# Project 02 — Step-Level Trajectory Grader

> **Build:** A harness that fails a run if the agent calls tools out of order or mutates state incorrectly, even if the final answer is correct.
>
> **Shows:** Grades the reasoning journey — a right answer hiding wrong steps is an outage.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/trajectory_grader/
├── spec.py                      # Declarative trajectory specs: ordering constraints (DAG of must-precede), required/forbidden tools, argument predicates, state invariants.
├── alignment.py                 # Reference↔actual alignment (weighted edit distance / LCS) with optional steps and permitted reorderings.
├── state.py                     # State-diff oracle: replays mutations against a model of the world and compares to expected end state; detects unauthorised and double writes.
├── checks.py                    # Rule library: order violations, redundant calls, forbidden calls, missing preconditions (e.g. check_license before add_to_cart), error-ignored, hallucinated tool names.
├── grader.py                    # TrajectoryGrader → Grade with per-step Findings; fails the run on any CRITICAL even if the final answer is correct.
├── adapters/compliance_checker.py # Adapter instrumenting this repo's compliance_checker agent into a Trajectory.
├── cli.py                       # `trajgrade run | explain <trajectory>`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Tool-order accuracy
- State correctness (exact end-state match)
- Right-answer-wrong-path rate
- Step efficiency (actual / reference steps)

## Acceptance criteria

- [ ] Fails a run with a correct final answer but out-of-order tool calls (test fixture)
- [ ] Detects incorrect/duplicate state mutations with step-located findings
- [ ] Grades are deterministic and explainable (each failure cites a step index)

## Interfaces

- **Library:** `import trajectory_grader` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run trajectory-grader --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/trajectory-grader`.
- **UI:** `apps/web` route `/projects/trajectory-grader`.
