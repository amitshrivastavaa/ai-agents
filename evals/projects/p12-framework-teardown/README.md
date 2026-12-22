# Project 12 — Public Framework Teardown

> **Build:** A reproducible eval suite exposing hidden failure modes and context-drift flaws of a popular open-source agent framework, with full methodology.
>
> **Shows:** Scientific rigour to find the truth and the communication to prove it.

**Status:** ready. The confirmatory study has run, and its report and raw data are
committed in [`results/ft-bf517bd85c51/`](results/ft-bf517bd85c51/REPORT.md).

- **What is studied:** LangChain's `create_agent`, which runs on LangGraph, with the
  middleware that ships with it. Five versions are tested: 1.0.0, 1.2.0, 1.4.0, 1.6.0
  and 1.7.1. Version 1.7.1 is the primary.
  - LangChain was chosen because it is the most widely used agent framework. The brief
    left the framework open.
  - Another framework is one more adapter in `adapters/`. The probes, the reference
    loop, the analysis and the UI do not change.
- **The framework is real; the model is scripted.**
  - Every episode runs the real `langchain` package from PyPI, in its own pinned
    environment.
  - A deterministic scripted policy plays the model. A run is therefore exactly
    repeatable, free, and needs no API key.
  - Results describe what the runtime does with messages, tools, errors and state.
    They do not describe model quality.
- **Pre-registered.** [`PREREGISTRATION.md`](PREREGISTRATION.md) fixes every
  hypothesis, arm, outcome, sample size, test and threshold. It was committed in
  `73c1cf6` before any confirmatory episode ran.
  - Every study records the plan's SHA-256 and checks it against the registered hash.
  - Every departure from the plan is listed in the report.

## Results (confirmatory study `ft-bf517bd85c51`)

11,280 episodes per pass, run twice. Primary version langchain 1.7.1. Holm-adjusted
across H1–H4.

| | Claim | Framework | Reference loop | Holm p | Decision |
| --- | --- | --- | --- | ---: | --- |
| H1 | `SummarizationMiddleware`'s default trim drops the user's opening constraint in long tool runs | kept 0/120 | kept 120/120 | < 0.0001 | **supported** |
| H2 | Under `ToolRetryMiddleware` defaults, exception text, secrets included, reaches the model | leaked 40/60 (67%) | leaked 0/60 | < 0.0001 | **supported** |
| H3 | `ToolRetryMiddleware` defaults retry side-effecting tools and duplicate charges | duplicated 103/180 (57%) | 0/180 | < 0.0001 | **supported** |
| H4 | A model outage that outlasts `ModelRetryMiddleware` ends as a normal-looking answer, and the fallback is never called | silent 60/60 | 0/60 | < 0.0001 | **supported** |
| H5 | Control: resuming from a checkpoint does not repeat completed side effects | duplicated 1/60 | 0/60 | — | equivalence not shown |

- **Robustness.**
  - Every supported hypothesis holds in each of the three seed blocks.
  - Each also holds on every other version where the arm exists, with one exception:
    H2 does not appear on 1.0.0.
  - Where an H1–H4 arm exists, its rate is the same on every version, except H2 on 1.0.0.
    H4's arm does not exist on 1.0.0.
- **What fixes each finding.** Every finding is about a default, and each default has
  a documented fix that removes it in this study:
  - H1: `trim_tokens_to_summarize=None` keeps 120/120.
  - H3: scoping retries to read-only tools (`tools=["lookup"]`) gives 0/180.
  - H4: listing `ModelRetryMiddleware` before `ModelFallbackMiddleware`
    (`lg_retry_outer`) gives 0/120.
- **H1 is not new.** It was reported upstream in
  [langchain-ai/langchain#41146](https://github.com/langchain-ai/langchain/issues/41146)
  (opened 2026-10-08), with a fix proposed in
  [#41681](https://github.com/langchain-ai/langchain/pull/41681). This study measures
  the effect; it does not claim the discovery.
  - Retention falls from 100% at L ≤ 50 to 0% at L ≥ 100, a slope of −0.40 per
    doubling of run length.
- **H5 and E1 (exploratory).** H5's equivalence margin cannot be met at n = 60, as the
  deviations explain. More interesting, the framework repeated a completed charge on
  resume in 1 of 60 runs on 1.7.1, and in 1–2 of 60 on every other version where it ran.
  - E1 was added after registration to look at this. It is descriptive only, with no
    test.
  - Duplicates appear when a side-effecting call returns at about the moment a sibling
    call fails: 0–7% at 0–5 ms charge latency, and 0 at 50 ms.
  - This is consistent with a race in LangGraph's parallel tool execution between the
    failing task's wake-up and the finishing sibling's checkpoint write. It is not
    isolated, and is **not** claimed as a confirmed defect.
- **Repeatability.**
  - The reference loop reproduced all 840 of its trajectory pairs byte for byte.
  - The framework's scores differ between identical runs only on the two
    checkpoint-resume probes, because of that timing.
  - For one run-time incident, see the deviations below.

[Read the full report](results/ft-bf517bd85c51/REPORT.md). It has every cell, the
seed-block replications, the drift curves, the environments, and three replay commands
per hypothesis.

## How it works

1. **Probes** (`probekit/probes.py`, standard library only). Each probe builds a small
   world with a seeded RNG: a user request, tools, a side-effect ledger and an injected
   fault. It then scores what happened. The six probes are `drift` (H1), `leak` (H2),
   `duplicate` (H3), `outage` (H4), `resume` (H5) and `inflight` (E1).
2. **Arms.** Each probe runs on several framework configurations: the default, the
   documented fix, and the relevant variants. Each also runs on the **reference loop**
   (`probekit/reference.py`, about 200 lines), a minimal agent loop that implements
   the behaviour each hypothesis calls correct.
3. **Environments** (`environments.py`).
   - Each langchain version is installed into its own Python 3.12 venv with
     `uv pip install langchain==V --exclude-newer <snapshot>`. Dependencies therefore
     resolve as they did on that date.
   - The resolved versions of `langgraph`, `langchain-core` and the rest are recorded
     with every study.
4. **Worker** (`adapters/langgraph_worker.py`). Each environment runs its episodes in a
   subprocess, in chunks of 40. The worker imports the real `create_agent`, wraps the
   scripted policy as a `BaseChatModel`, and returns each episode's trajectory and
   score as JSON.
5. **Trajectories** (`probekit/trace.py`).
   - Every model call's full input, every tool attempt and the final state are
     recorded, with messages stored once by content hash.
   - An episode's hash ignores only the order of tool calls inside one concurrent batch
     and random UUIDs.
   - A framework run and a reference run that send the model the same messages
     therefore share a hash.
6. **Analysis** (`analysis.py`).
   - Wilson intervals, Newcombe differences and a one-sided Fisher exact test.
   - Holm correction across H1–H4.
   - H5's equivalence bound, the seed-block replications, the drift slopes (OLS on
     log₂ L with a bootstrap interval) and the per-cell descriptives.
   - The report is always recomputed from the stored episodes.
7. **Self-test** (`selftest.py`). Before any verdict is trusted, the whole pipeline is
   run against two reference loops for each hypothesis: one with a known flaw planted,
   one clean.
   - Each test must flag the flawed loop and clear the clean one.
   - All 10 checks pass.
8. **Study** (`study.py`).
   - Runs every job and repeats it for the determinism check.
   - Stores `study.json`, `episodes.jsonl.gz` and every trajectory.
   - Marks a study confirmatory only if it is the full pre-registered design on every
     registered version.
   - Runs below full scale use a separate seed range.

## Use it

```bash
uv run framework-teardown prereg              # the plan still matches its committed hash
uv run framework-teardown selftest --save     # 10 planted-flaw checks (no framework needed)
uv run framework-teardown versions --build    # install the six environments (needs PyPI)
uv run framework-teardown run --env 1.7.1 --scale 0.05   # a quick exploratory study
uv run framework-teardown reproduce           # the full confirmatory study + report
uv run framework-teardown report <study-id> --out <dir>
uv run framework-teardown replay <study-id> --probe leak --arm lg_toolretry \
    --env 1.7.1 --seed 1000000 --params '{}'  # re-run one episode, compare its hash
```

- `reproduce` exits non-zero unless the study is confirmatory and the reference loop
  was fully deterministic. On a laptop-class machine the full study takes about 30
  minutes.
- The committed `results/` hold the study record, every episode's score and hash, the
  report and the figures (0.8 MB in all).
  - The full trajectories (120 MB) are not committed.
  - `replay` regenerates any episode and checks that it reproduces the recorded hash.
- To serve the committed study in the UI, copy `results/ft-bf517bd85c51/{study.json,
  episodes.jsonl.gz}` into `data/framework-teardown/studies/ft-bf517bd85c51/`.

**API** (under `/api/v1/framework-teardown`):

| Endpoint | Returns |
| --- | --- |
| `GET /overview` | plan status, environments, probes and arms, latest studies, self-test |
| `GET /prereg` | the plan, its hash and whether git confirms its commit |
| `POST /studies`, `GET /job` | start a study in the background and follow its progress (409 if one is running) |
| `GET /studies`, `GET /studies/{id}` | list studies; one study, analysis recomputed from its episodes |
| `GET /studies/{id}/episodes` | episodes, filterable by probe, arm, version, status and outcome |
| `GET /studies/{id}/trajectory` | one episode's events with every model input resolved |
| `POST /studies/{id}/replay` | re-run an episode and compare hashes |
| `GET /studies/{id}/figures/{name}.svg`, `GET /studies/{id}/report` | the report's figures and Markdown |
| `POST /selftest` | run and save the self-test |

**UI** (`/projects/framework-teardown`) has six tabs:
- **Results:** verdicts with interval charts per version, the H1 upstream credit, E1,
  and a study launcher.
- **Drift curves.**
- **Versions:** the decision matrix and the resolved packages.
- **Episodes:** a trajectory viewer with replay.
- **Method:** the plan's hash check, repeatability and the deviations.
- **Self-test.**

## Deviations and threats

These are stated in full in the report.

**Deviations from the plan:**
- **1.2.0 cannot be imported** at the registered snapshot, because of a dependency
  mismatch inside LangGraph. It is reported as a harness error. A release-date
  environment (`1.2.0@release`) is added and labelled as a deviation.
- **H5's margin is unreachable** as written: 0/60 has a Wilson upper bound of 0.0602,
  which is above 0.06.
- **`recursion_limit` is 10,000** in every framework run.
- **The hash normalisation**, described under Trajectories above.
- **E1 and a self-test correction** both came after registration.
- **A 20-second incident during the run.** An exception class in the probe kit was
  renamed and then reverted. The effects:
  - 180 non-confirmatory trajectories on 1.4.0 recorded the other name. Their scores
    are unaffected.
  - 20 exploratory E1 episodes failed.
  - No confirmatory arm was touched.

**Threats to validity:**
- Scripted models show which paths the runtime takes, not how often a real model
  would take them.
- Only one framework is studied.
- The claims are about defaults.
- Two harness development runs used early confirmatory seeds. This is disclosed, and
  they changed nothing in the design.

## Tests

- **Offline unit tests:** the statistics against published values, the probes'
  determinism and planted flaws, the analysis, persistence, the CLI and the self-test.
- **Worker tests** against a real environment:
  `FRAMEWORK_TEARDOWN_PYTHON=<env>/bin/python uv run pytest tests/test_worker.py`.
- **CI** (`.github/workflows/framework-teardown.yml`) checks the plan hash and runs
  the self-test. It then installs every version from PyPI and runs the worker tests
  and a 5% exploratory study.
