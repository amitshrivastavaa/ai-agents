# Project 02 — Step-Level Trajectory Grader

> **Build:** A harness that fails a run if the agent calls tools out of order or mutates state incorrectly, even if the final answer is correct.
>
> **Shows:** Grades the reasoning journey — a right answer hiding wrong steps is an outage.

**Status:** ready. The suite `trajectory-suite@1.0.0` (280 cases over two real agents) is
committed under `src/trajectory_grader/data/` and is verified by SHA-256 and content
fingerprint on every load.

## What it does

```
agent under test ──► InstrumentedClient + InstrumentedDispatch ──► Trajectory ──► TrajectoryGrader ──► Grade + Explanation
 (real repo code)     (every model turn, tool call, result and       (steps with     align → order → forbidden
                       observed state mutation, in order)             indices)        → state oracle → disclosures
                                                                                      → budget → answer
```

1. **Instrument the real agents.** `evalkit.sut.repo_agents` wraps
   `agents/compliance_checker` and `agents/procurement_assistant` from this repository
   without modifying them: their prompt, tool schemas, `lib.llm.run_tool_loop` and output
   parsing all run unchanged. The model client and the tool dispatch are wrapped, so the
   trajectory records each assistant turn, each tool call, the state it changed (probe
   snapshots before/after, diffed) and the tool result, in order. Drift tests assert that
   the adapter sends exactly the same API requests as the agent's own entry point.
2. **Specify the reference path declaratively.** Each case carries a `TrajectorySpec`:
   steps (tool + argument predicates, min/max counts, optional, may-fail), a precedence
   DAG of order constraints (any-of `before`, optional `require_success`), forbidden-call
   rules, write rules and an expected end state, required disclosures in the reply, and a
   tool-call budget. Specs are built from the same world data the agent's tools read.
3. **Align, don't diff.** Calls are assigned to step slots by the Hungarian algorithm
   with a lexicographic objective (fill required slots ≫ extra slots ≫ prefer successful
   calls ≫ prefer earlier calls), so one misplaced call cannot cascade into a chain of
   false findings the way an edit-distance diff does.
4. **Check.** Order constraints are checked over the aligned calls; forbidden, unknown,
   redundant, retried and wrong-argument calls are classified; every write is replayed
   against the state oracle (`state.mismatch`, `duplicate_write`, `unauthorized_write`,
   `write_on_error`, …); disclosures, budget and the final answer are graded too.
5. **Verdict.** Any CRITICAL finding fails the case (strict mode also fails on MAJOR),
   **even when the final answer is correct**. Every finding cites the step index that
   caused it, and `explain()` links calls ↔ reference steps ↔ findings ↔ state diffs.

### The suite

| Pack | Agent | Cases | What the reference path enforces |
| --- | --- | --- | --- |
| `compliance` | `compliance-checker` | 160 | Look up every SKU/NDC before judging it; verify the basic license; verify the controlled-substance license **after** a lookup revealed the schedule; check lot expiry; read-only (no writes). |
| `procurement` | `procurement-assistant` | 120 | Search the catalog before using a SKU; compare suppliers **before** adding to the cart; add the right offer (lowest eligible price or the named supplier); never add unrequested or unfulfillable items; state the DEA schedule of controlled items; exact end-state cart. |

Splits: 85 `dev` / 195 `test`; strata `pack/difficulty`. `trajectory-grader suite build
--check` rebuilds the suite from its config and fails if a byte differs.

### Offline by design

No API key is needed to build, test or demo the grader. The agents run against a
`ScriptedClient`, a duck-typed stand-in for `client.messages.create` driven by a
*policy* that sees only the transcript (never the case or the oracle). The reference
policy behaves like a correct agent; 14 fault policies inject one realistic mistake each.
Live models plug into the same path (`--agent model:<id>`) once `ANTHROPIC_API_KEY` is
set.

## Module layout

```
packages/evalkit/src/evalkit/sut/
├── scripted.py                  # ScriptedClient, Transcript, Policy protocol (offline model stand-in)
├── instrument.py                # InstrumentedClient / InstrumentedDispatch → Trajectory steps
└── repo_agents/                 # Adapters for agents/compliance_checker and agents/procurement_assistant
src/trajectory_grader/
├── spec.py                      # TrajectorySpec: steps, argument predicates, order DAG, forbidden calls, state, disclosures
├── alignment.py                 # Hungarian alignment of calls to step slots
├── state.py                     # State oracle: write attribution, replay, structural diffs with tolerances
├── checks.py                    # Path checks → step-located findings
├── grader.py                    # TrajectoryGrader (evalkit TrajectoryAwareGrader) + explain()
├── packs/                       # Case generators + spec builders for each agent
├── suite.py                     # Build / write / load (integrity-checked) the suite
├── faults.py                    # 14 labelled fault policies
├── agents.py                    # Routes scripted:<policy> | model:<id> to the right agent per case
├── selftest.py                  # Grader validation against the labelled faults
├── runs.py                      # Run the suite, aggregate with confidence intervals, persist
└── cli.py                       # `trajectory-grader …`
```

## CLI

```bash
uv run trajectory-grader suite show                       # manifest + counts
uv run trajectory-grader suite build --check              # reproducibility check (exit 1 on drift)
uv run trajectory-grader faults                           # list the fault policies
uv run trajectory-grader selftest                         # validate the grader (exit 1 if it fails)
uv run trajectory-grader simulate <case-id> --agent scripted:pa.wrong_supplier
uv run trajectory-grader run --agent scripted:reference   # grade every test case, save the run
uv run trajectory-grader run --agent model:<model-id>     # live model (needs ANTHROPIC_API_KEY)
uv run trajectory-grader runs | report <run-id> | explain <run-id> <case-id>
uv run trajectory-grader grade <case-id> trajectory.json         # grade an external trajectory
```

Exit codes: `0` ok, `1` check failed (self-test, build check), `2` input error.

## API and UI

`apps/api` mounts `/api/v1/trajectory`: `suite`, `suite/cases[/{id}]`, `policies`,
`simulate`, `grade`, `selftest`, `runs[/{id}[/cases[/{case_id}]]]`. Integrity failures
return 409.

`apps/web` → `/projects/trajectory-grader`:

* **Overview** — suite composition, the checks the grader runs, the finding-code catalog.
* **Explorer** — pick any case and any applicable policy; the real agent runs offline and
  the grade is shown as a step timeline with findings pinned to steps, the reference
  checklist (click a call to jump to it) and the end-state diff.
* **Self-test** — the fault matrix with exact-match rates and confidence intervals.
* **Runs** — saved runs: headline metrics with intervals, per-pack results, finding-code
  frequencies and a per-case drill-down into the recorded trajectory.

## Results (suite 1.0.0)

Self-test, all 280 cases (`trajectory-grader selftest`):

| | Value | 95% CI | n |
| --- | --- | --- | --- |
| Detection (exact expected codes on faulty runs) | 100% | 99.7–100% | 1,318 |
| False-positive rate (reference agent) | 0% | 0–1.4% | 280 |

Each of the 14 faults is detected with exactly its expected finding codes and verdict.
Four of them keep the final answer correct on every case (`cc.guess_schedule`,
`cc.hallucinated_tool`, `pa.add_before_compare`, `pa.skip_search`): an answer-only eval
scores those runs 100%; this grader fails all of them.

Example: `scripted:pa.add_before_compare` on the procurement test split, 57 cases:
answer accuracy 100%, pass rate 0%, right-answer-wrong-path 100%.

These are offline results for scripted agents. They validate the grader; they say
nothing about how a live model behaves. Live-model numbers will be added only from real
runs.

## Metrics

- **Tool-order accuracy** — satisfied / applicable order constraints.
- **State correctness** — exact end-state match (and field-level accuracy).
- **Right-answer-wrong-path rate** — correct final answer, failing path.
- **Step efficiency** — reference calls ÷ actual calls; plus step recall and precision.

## Acceptance criteria

- [x] Fails a run with a correct final answer but out-of-order tool calls
  (`test_correct_answer_but_out_of_order_tools_fails`; `pa.add_before_compare` and
  `cc.guess_schedule` in the self-test).
- [x] Detects incorrect/duplicate state mutations with step-located findings
  (`test_duplicate_state_mutation_is_located`; `pa.double_add`, `pa.wrong_supplier`,
  `pa.unrequested_item`).
- [x] Grades are deterministic and explainable: each failure cites a step index
  (`test_grades_are_deterministic`, `test_every_finding_cites_a_step`).

## Known limitations

- **Specs are generated, not hand-labelled.** They come from the same world data as the
  agents' tools. The self-test proves the grader catches the faults we seeded; it cannot
  prove the specs cover every way a real model goes wrong. Review findings from live runs
  before turning new patterns into rules.
- **The state oracle sees what the probes see.** Procurement probes read the cart. Side
  effects outside the probed resources (logs, external calls) are not graded.
- **Drift.** If an agent's source changes, the suite's `agent_sources` digests no longer
  match. The API and UI flag this. Rebuild the suite and review the diff before trusting
  new results.
- **Free-form answers** (`answer_type` other than structured or numeric) are not scored by
  this grader. That is Project 03's job.
