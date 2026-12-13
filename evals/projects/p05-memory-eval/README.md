# Project 05 — Multi-Turn State & Memory Eval

> **Build:** A 20-turn conversation that forces recall of a strict constraint from turn 2 and its flawless application at turn 18 without context drift.
>
> **Shows:** Measures state management and episodic recall in long workflows.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/memory_eval/
├── scenarios.py                 # 20-turn scripted conversations: constraint set at turn 2 (e.g. 'never order from supplier X', 'budget ≤ $5k'), distractors, topic shifts, conflicting-but-lower-priority updates, probe at turn 18.
├── simulator.py                 # Deterministic user simulator (scripted + optional LLM paraphraser) driving the agent turn by turn.
├── probes.py                    # Constraint checkers (programmatic) applied to every turn's output and tool calls, not just the probe turn.
├── drift.py                     # Drift metrics: violation onset turn, recall curve vs distance, survival analysis over turns.
├── cli.py                       # `memory run --scenarios all`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Constraint recall at turn 18
- Violation rate across all turns
- Drift onset turn (Kaplan–Meier median)
- Recall vs turn-distance curve

## Acceptance criteria

- [ ] Every scenario has a programmatic checker (no judge needed)
- [ ] Detects violations in tool calls, not only text
- [ ] Ablation: same scenario without distractors to isolate drift

## Interfaces

- **Library:** `import memory_eval` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run memory-eval --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/memory-eval`.
- **UI:** `apps/web` route `/projects/memory-eval`.
