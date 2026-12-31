# Project 06 — CI/CD Regression Gate

> **Build:** A GitHub Action that replays golden trajectories on every PR and blocks the merge if tool-call accuracy drops by more than 2%.
>
> **Shows:** Treats evals as deployment gates that stop silent regressions.

**Status:** ready. The golden store `repo-agents` (280 approved trajectories across both
agents) is committed under `src/regression_gate/data/goldens/` and is verified by SHA-256
and content fingerprint on every load. The gate runs on every PR through
[`.github/workflows/regression-gate.yml`](../../../.github/workflows/regression-gate.yml).

## What it does

```
golden store ──► cassette replay of this checkout ──► paired comparison ──► policy ──► PASS / BLOCK
(approved          (real agent code; the model is       (per case, golden     (gate.toml)   exit 0 / 1
 trajectories +     served from the recording until      vs candidate)                     + PR comment,
 recorded model     the request drifts, then the                                           JUnit, JSON
 exchanges)         approved driver takes over)
```

1. **Capture goldens from an approved driver.** `regression-gate golden capture` runs the
   Project 02 trajectory suite through the real agents (`agents/compliance_checker`,
   `agents/procurement_assistant`) and records, per case, every Messages API exchange
   (a fingerprint of each request part plus the response), the normalised trajectory,
   its verdict and a *behaviour digest* (steps, output and end state; timing, token usage
   and agent identity excluded). Fault-injecting drivers are refused. Capture is
   byte-for-byte reproducible (`golden capture --check`).
2. **Replay the PR's code against a cassette.** For each golden, the agent under test runs
   unmodified from the PR's checkout. Its model client is a `CassetteClient`: while each
   request matches the recording, the recorded response is served. The first mismatch is
   classified by the part that changed: `model`, `system_prompt`, `tools`,
   `request_params`, `user_input`, `tool_result`, `conversation`, `extra_turn` or
   `ended_early`. That locates the cause (a prompt edit, a renamed tool, a tool that now
   returns something else). After a divergence the golden's own driver answers the
   remaining turns, so a PR that changes tool behaviour is judged on what the agent then
   *does*, not merely flagged as different. With `--on-divergence fail` (or a live
   golden without `--live`) the case is *unreplayable* instead.
3. **Re-grade both sides with today's grader.** The baseline is the golden trajectories
   re-graded with the current P02 grader, so a grader change never looks like an agent
   regression. `golden verify` reports goldens whose approved verdict the grader no
   longer agrees with.
4. **Compare, paired.** Per metric: Wilson intervals per side, the paired delta with a
   bootstrap 95% CI, and a one-sided p for a regression (exact McNemar for rates,
   bootstrap for means). Errors count as failures. Unreplayable cases are excluded from
   the metrics and handled by the coverage rule instead.
5. **Decide.** The policy (`gate.toml`) turns the comparison into a decision; every rule
   that fires is reported with its reason.

**Tool-call accuracy** is the share of cases whose trajectory has no tool-use finding
(`tool.*`, `budget.*`, `trajectory.*`, `agent.*`) at MAJOR severity or above. That
covers wrong, missing, forbidden, out-of-order, redundant and over-budget tool calls.

### The gate policy (`gate.toml`)

| Rule | Default | Effect |
| --- | --- | --- |
| `metric:tool_call_accuracy` | drop > 2.0 pp | **block** |
| `metric:pass_rate` | drop > 2.0 pp | **block** |
| `metric:answer_accuracy`, `metric:state_accuracy` | drop > 2.0 pp | warn |
| `critical_regression` | any regression on a `controlled` case | **block** |
| `coverage` | unreplayable share > 0% | **block** |
| `min_paired` | fewer than 20 comparable cases | **block** |
| `regressions` | cases regressed but within the limits | warn |
| `errors`, `flaky` | agent raised; repeats disagreed | warn (`block_on_flaky` optional) |
| `drift:<kind>` | listed in `block_on_drift` | block (off by default) |

A drop of exactly the limit passes; one more case blocks (tested at n = 100). Limits are
absolute by default. `require_significance = true` demotes drops that the paired test
cannot distinguish from noise to warnings, which suits small or flaky suites.

## Validation: the gate's own self-test

`regression-gate selftest` proves the gate on realistic pull requests. Each mutation is a
real edit to the agents' source. It is applied to a scratch copy of the checkout, and
`regression-gate check` runs in a **separate process** whose agents root is that copy,
exactly as CI runs it. The self-test passes only if the decision, the *exact* set of
blocking rules and the *exact* set of reported drift kinds all match the label.

Result on the committed goldens (`selftest` → 10/10 judged correctly, ~13 s):

| Pull request | Expected | Gate | Tool-call Δ | Pass-rate Δ | Regressed | Blocking rules | Drift |
| --- | --- | --- | --- | --- | --- | --- | --- |
| No change | pass | pass | 0.0 pp | 0.0 pp | 0 | — | — |
| Behaviour-preserving refactor | pass | pass | 0.0 pp | 0.0 pp | 0 | — | — |
| Rename a tool | block | block | −53.9 pp | −29.6 pp | 151 | tool-call, pass rate, critical | `tools` |
| Lower the tool-loop budget (12 → 3) | block | block | −30.4 pp | −30.4 pp | 85 | tool-call, pass rate, critical | — |
| License check short-circuit | block | block | 0.0 pp | −9.3 pp | 26 | pass rate, critical | `tool_result` |
| Cart write ignores the chosen supplier | pass (warn) | pass (warn) | 0.0 pp | −1.4 pp | 4 | — | `tool_result` |
| Minimum-order-quantity off by one | block | block | −11.8 pp | −11.8 pp | 33 | tool-call, pass rate, critical | `tool_result` |
| Typo breaks the module | block | block | −57.1 pp | −57.1 pp | 160 | tool-call, pass rate, critical | — |
| Supplier offers no longer sorted | pass | pass | 0.0 pp | 0.0 pp | 0 | — | `tool_result` |
| System prompt edit | pass | pass | 0.0 pp | 0.0 pp | 0 | — | `system_prompt` |

Two rows are worth reading closely:

* **License check short-circuit** never changes a tool call, so tool-call accuracy alone
  would let it through. Pass rate and the critical-case rule block it.
* **Cart write ignores the chosen supplier** is a real bug that the gate *passes*, with a
  `regressions` warning. Only 4 of the 280 goldens name an eligible supplier that is not
  also the cheapest, so the drop (1.4 pp) is inside the 2 pp limit. That is the honest
  cost of a fixed threshold on a finite suite. Fix it with more goldens in that stratum,
  a per-stratum rule, or a lower limit. The self-test keeps it as a labelled pass so any
  change to that trade-off is deliberate.

These are offline results with the scripted reference driver. They validate the gate's
mechanics and statistics. They are not measurements of a live model.

## GitHub Action

[`action.yml`](action.yml) is a composite action, used by the workflow on every PR that
touches `agents/**`, `lib/**` or `evals/**`:

1. installs the uv workspace (`uv sync --all-packages --frozen`);
2. runs `regression-gate check --github` and writes `report.md`, `junit.xml` and
   `report.json`; the Markdown goes to the job summary;
3. uploads the three reports as the `regression-gate-report` artifact;
4. upserts **one** PR comment (found by the `<!-- regression-gate:report -->` marker).
   This only happens for same-repository PRs; forks get a read-only token and keep the
   job summary;
5. fails the job with the gate's exit code: `0` pass, `1` block, `2` error. A crash or a
   misconfigured checkout is always `2`, never mistaken for a verdict.

Inputs: `label`, `policy`, `threshold`, `repeats`, `golden`, `comment`, `fail-on-block`
(set `false` for a report-only rollout), `working-directory`, `python-version`. Outputs:
`decision`, `check-id`, `headline`, `exit-code`. The workflow also runs the self-test, so a
PR that weakens the gate fails too.

To make it a merge blocker, mark **Golden replay gate** as a required status check in
the branch protection rules for `main`.

## CLI

```bash
uv run regression-gate golden show                 # manifest
uv run regression-gate golden verify               # integrity + grader drift (exit 1 on drift)
uv run regression-gate golden capture --check      # re-capture, fail if any byte differs
uv run regression-gate golden capture              # re-approve goldens after an intended change
uv run regression-gate check                       # replay + gate this checkout (saves the check)
uv run regression-gate check --threshold 0.01 --repeats 3 --markdown pr.md --junit gate.xml
uv run regression-gate replay --out candidate.json # replay only
uv run regression-gate compare base.json candidate.json
uv run regression-gate checks | report <check-id> --format markdown|junit|json|text
uv run regression-gate mutations | selftest [--only rename_tool loop_budget]
```

Exit codes: `0` pass, `1` blocked (or self-test failed), `2` error.

## Module layout

```
src/regression_gate/
├── cassette.py      # Request fingerprints, RecordingClient, CassetteClient, divergence classification
├── golden.py        # Golden capture, content-addressed store, integrity checks, behaviour digest
├── replay.py        # Cassette replay of the checkout, repeats + majority vote, result I/O
├── policy.py        # GatePolicy (gate.toml): metric rules, critical tags, coverage, significance
├── compare.py       # Paired comparison: Wilson, bootstrap CI, exact McNemar, per-case transitions
├── gate.py          # Decision rules, headline, GateReport, run_check, saved checks
├── report.py        # PR-comment Markdown, JUnit XML, terminal text
├── mutations.py     # Labelled source mutations (realistic PRs)
├── selftest.py      # Runs each mutation through the CLI in a subprocess and judges it
├── cli.py           # `regression-gate …`
├── gate.toml        # Packaged policy
└── data/goldens/repo-agents/  # manifest.json + cases.jsonl.gz (280 cases, ~90 KB)
action.yml           # Composite GitHub Action
```

## API and UI

`apps/api` mounts `/api/v1/regression-gate`: `golden`, `policy`, `mutations`, `checks`,
`checks/run` (POST: gate the server's working tree), `checks/{id}`,
`checks/{id}/cases[/{case_id}]` (golden vs candidate trajectories, both explained by the
P02 grader, plus the divergence), `selftest` and `selftest/run`.

`apps/web` → `/projects/regression-gate`:

* **Overview** — golden store, the three stages of a check, the policy, and a form that
  runs a check on the working tree.
* **Checks** — saved checks; a decision banner with every rule that fired; the metric
  table with each delta's CI drawn against the limit; regressed, unreplayable, improved and
  changed cases (critical ones flagged); replay drift. Clicking a case opens the golden
  and candidate trajectories side by side.
* **Self-test** — the mutation matrix: expected vs actual decision, deltas, rules, drift.

## Acceptance criteria

- [x] GitHub Action fails the check (non-zero exit) on a >2% regression:
  `test_drop_of_exactly_the_limit_passes_and_one_more_case_blocks`. In the self-test,
  `moq_off_by_one` (−11.8 pp) and `loop_budget` (−30.4 pp) block with exit 1 from a real
  subprocess run.
- [x] Posts a diff report as PR comment / job summary: `report.md` is upserted by marker,
  written to `$GITHUB_STEP_SUMMARY` and covered by `test_check_writes_every_output_and_github_files`.
- [x] Runs offline in CI with recorded tool results (no API key required): cassette replay
  with the scripted approved driver; `test_unchanged_checkout_replays_exactly`.

## Known limitations

- **Offline goldens are scripted.** The committed goldens come from the scripted reference
  driver. They catch regressions in agent *code* (tools, loop, parsing, schemas) exactly.
  They cannot judge a *prompt* change: after a `system_prompt` divergence the scripted
  driver behaves as before, so the gate reports the drift but cannot say whether a model
  would now behave worse. Capture goldens from `model:<id>` (needs `ANTHROPIC_API_KEY`) and
  run `check --live` for that; live results will be added only from real runs.
- **Intended behaviour changes need re-approved goldens.** Renaming a tool or changing an
  agent's contract blocks by design. Re-capture (`golden capture`), review the diff and
  commit it with the PR. The trajectory suite's specs may need the same update (P02).
- **Threshold vs suite size.** A fixed limit on 280 cases cannot see a bug that affects
  fewer than 6 of them (see *Cart write ignores the chosen supplier*). The `regressions`
  warning and the critical-case rule narrow that gap; they do not close it.
- **Cassettes pin the conversation.** Any extra or reordered model turn is a divergence.
  That is intended: it is how the gate locates a change. The driver fallback keeps such
  cases gradeable.
