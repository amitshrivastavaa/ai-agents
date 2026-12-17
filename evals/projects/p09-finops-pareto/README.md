# Project 09 — FinOps Pareto Curve Generator

> **Build:** Pareto curves across 5 model/prompt configurations to pick the one reaching 95% accuracy at the lowest token cost.
>
> **Shows:** Treats AI as unit economics: the smartest agent is useless if it's unaffordable.

**Status:** ready. Everything runs offline. A live sweep needs an API key; none has been
run here. **Every number below comes from the simulated backend**: a stated behavioural
model, not real model results. The pipeline around it is the real one (agent, grader,
runner, price book), and the self-test checks it against planted ground truth.

## What it does

1. **Configs.** A config is everything that changes cost or accuracy:
   - model;
   - prompt variant (`standard`, `lean`, `checklist`);
   - reasoning effort;
   - `max_tokens`.

   Its version (`cfg-…`) is a content hash of those fields, including the prompt text.
   Editing a prompt without bumping its version still yields a new config version. The
   default grid has five configs:

   | id | model tier | prompt | effort |
   | --- | --- | --- | --- |
   | `large-high` | large | standard | high |
   | `large-low` | large | standard | low |
   | `mid-checklist` | mid | checklist | low |
   | `mid-lean` | mid | lean | medium |
   | `small-lean` | small | lean | default |

   You can pass your own as JSON (`--configs`, or "edit configs" in the UI). Every model
   must be in the price book (`evalkit.providers.pricing`); a config whose cost cannot be
   computed is rejected.
2. **Sweep.** Every config answers the **same** stratified sample of
   `procurement-golden@1.0.0`:
   - 300 cases by default, proportional over the 15 `category/difficulty` strata.
   - Drawn from the dev and test splits. The holdout is excluded, because choosing a config
     is tuning, and the holdout exists to score the final choice.

   Each case runs through the platform's `ModelAgent` (structured-output answer), the
   shared runner and the answer grader. Each case is billed from its own provider usage ×
   the price book.
3. **Reconciliation.** Each run's bill is computed three independent ways:
   - provider-reported per-case costs, summed;
   - token counts × the price book, recomputed per case;
   - the runner's usage total.

   They must agree to 1e-9 USD. A stale price, a provider that bills differently or a lost
   trajectory fails the run's reconciliation, and the failure is surfaced as a sweep warning.
4. **Frontier.** A config is on the frontier when no other config is at least as cheap
   (mean cost per task) and at least as accurate, and strictly better on one. Uncertainty
   comes from a **paired** bootstrap: every replicate resamples cases once, for all configs
   together, which preserves the correlation between them (a hard case is hard for every
   config). From the replicates come:
   - intervals for cost per task, cost per correct task and latency p50/p95;
   - each config's **frontier probability**: the share of replicates in which it is
     non-dominated;
   - a **best-accuracy-within-budget band** over a log grid of per-task budgets.
5. **Selection.** A config is eligible only when the **lower bound** of its accuracy
   interval (Wilson, 95%) clears the target. The cheapest eligible config wins, on mean
   cost per task or on cost per correct task. The report also shows:
   - the *naive* point-estimate choice, flagged when it differs;
   - the paired comparison of the chosen config against the most accurate one (accuracy
     delta CI, McNemar);
   - for every config rejected only on its interval, how many graded cases would be needed
     for its bound to clear the target if its accuracy held.

   Re-selecting at another target or objective is arithmetic on the stored sweep, with no
   model calls.

### Errors, refusals and truncation

- **Harness errors** (transport failures, timeouts) are excluded from accuracy and cost,
  and counted in a warning.
- **Refusals and unparseable answers** are the agent's own behaviour: they count as wrong,
  and they are billed.
- **Running out of `max_tokens`** truncates the answer, which then fails to parse. That is
  how a too-small `max_tokens` shows up.

## Quick start

```bash
uv run finops-pareto configs                       # the grid, with versions and prices
uv run finops-pareto sweep --out ./frontier        # simulated sweep + exports
uv run finops-pareto frontier --target 0.97        # re-select at another target
uv run finops-pareto frontier --format csv         # or json; --png chart.png
uv run finops-pareto export <sweep-id> --out dir   # frontier.json/.csv/.png, cases.csv
uv run finops-pareto selftest                      # planted-truth checks
uv run finops-pareto simulation                    # the simulated backend's assumptions
```

`frontier --fail-if-none` exits 2 when no config's lower bound reaches the target, for use
as a CI gate.

### Live sweeps

```bash
EVALKIT_ANTHROPIC_API_KEY=... uv run finops-pareto sweep --backend live --max-cost 5
```

- A live sweep is refused without `--max-cost`.
- Calls stop once spend reaches the cap. Requests already in flight (up to `--concurrency`,
  default 8) still complete, so the overshoot is bounded by that many responses.
- Live costs come from the provider's reported token usage. The same three-way
  reconciliation applies.

## The simulated backend, stated plainly

Without a key, `SimulatedProvider` stands in for the model. It is the only simulated
component. It answers from the behavioural model in `simulate.py`:

- **Accuracy.** `P(correct) = sigmoid(skill[model] + effort_bonus + prompt_bonus −
  difficulty_offset − category_offset + case_effect)`.
  - `case_effect` is a per-case latent shared by all configs.
  - Draws are correlated across configs (ρ = 0.5).
- **Tokens.**
  - Input tokens are counted from the real prompt text (≈4 characters per token), so a
    longer prompt really costs more.
  - Output tokens = the JSON answer + simulated reasoning tokens, which scale with effort,
    model and difficulty, with log-normal noise.
- **Latency.** Time to first token + output tokens ÷ throughput, with noise.
- **Failures.** Wrong answers are sometimes refusals (4%) or unparseable text (2–12%,
  depending on the prompt).

The skill, bonus and throughput numbers were chosen so the default grid shows the
behaviours the method must handle: a dominated config, and a config that clears 95% on
its point estimate but not on its interval. **They are not measurements of any model**,
and the sweep records them verbatim, stamps `simulated: true` on every export, and puts
"SIMULATED" in the PNG title.

The arithmetic is exact: costs are the price book applied to the simulated token counts.

## Result (simulated; seed 7, 300 cases)

Sweep `fp-8523c976a992`. Intervals are 95%; P(front) is the share of 2,000 paired bootstrap
replicates in which the config is non-dominated.

| config | accuracy [95% CI] | cost / task | cost / correct | p50 | p95 | P(front) | status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| small-lean | 67.3% [61.8%, 72.4%] | $0.00018 | $0.00026 | 1.7 s | 3.8 s | 100% | frontier |
| mid-checklist | 96.0% [93.1%, 97.7%] | $0.00259 | $0.00270 | 2.1 s | 4.5 s | 100% | frontier · naive pick (unsafe) |
| **large-low** | **98.0% [95.7%, 99.1%]** | **$0.00520** | **$0.00531** | 3.5 s | 6.9 s | 93% | **selected** |
| mid-lean | 94.0% [90.7%, 96.2%] | $0.00754 | $0.00802 | 6.4 s | 16.4 s | 0% | dominated by large-low, mid-checklist |
| large-high | 98.7% [96.6%, 99.5%] | $0.03768 | $0.03819 | 22.6 s | 58.3 s | 70% | frontier |

- **Selected:** `large-low`, the cheapest config whose lower bound (95.7%) clears 95%. It
  saves 86.2% per task against `large-high`.
- **Rejected naive pick:** point-estimate selection would pick `mid-checklist` (96.0%),
  which is half the cost, but its lower bound is 93.1%. At this accuracy the bound would
  clear 95% only at ~1,848 graded cases.
- **At a 97% target:** no config qualifies. `large-high` would need ~432 cases.
- **Reconciliation:** every run's bill reconciled three ways.

## Self-test (13/13)

The self-test does not use the simulation. A `PlantedProvider` answers an exactly known
number of 200 cases correctly, with fixed token counts, so every expected value can be
computed by hand. In the planted grid, `cheap-risky` scores 96.0%: above 95% on the point
estimate and below it on the Wilson bound.

| check | verifies |
| --- | --- |
| `cost_exact` | mean cost per task = price book × planted tokens; every run reconciles |
| `accuracy_exact` | exactly the planted number of correct answers per config, with Wilson bounds |
| `frontier_excludes_dominated` | the dominated config is excluded; the other four form the frontier |
| `selects_on_lower_bound` | picks `safe` (99.5%), refuses `cheap-risky` (96.0%, bound 92.3%), flags it as the unsafe naive pick |
| `saving_and_paired_delta` | exact saving vs `premium`; paired accuracy delta = −1 case |
| `cases_needed_minimal` | the reported n is the smallest at which the bound clears the target |
| `unattainable_target` | at 99.9% nothing is selected, with an explanation |
| `reconciliation_catches_misbilling` | a provider billing at half rate fails reconciliation for that run only |
| `harness_errors_excluded` | 10 transport failures: denominator 190, not billed, warning raised |
| `live_budget_cap` | live without a cap is refused; with a cap it stops |
| `deterministic` | the same spec gives the same sweep id and a byte-identical analysis |
| `interval_coverage` | over 300 planted replications, the accuracy and cost intervals cover the truth (0.95 / 0.93) |
| `exports_consistent` | CSV rows per config and per case; the JSON carries the same frontier and selection |

## Exports

| file | contents |
| --- | --- |
| `frontier.json` | configs with every estimate, the frontier, the band, the selection, warnings, `simulated` |
| `frontier.csv` | one row per config: spec, version, accuracy and CI, cost / task and CI, cost / correct, latency, frontier, P(frontier), eligible, selected, naive, reconciled, simulated |
| `cases.csv` | one row per config × case: verdict, failure kind, tokens, exact cost, latency (for finance reconciliation) |
| `frontier.png` | the frontier chart: error bars on both axes, band, target line, selected ring, direct labels; "SIMULATED" in the title when it is |

## Modules

```
src/finops_pareto/
├── configs.py    # versioned SweepConfig and PromptVariant; the default grid; config-file loading
├── simulate.py   # SimulatedProvider and its SimulationModel (the offline backend)
├── sweep.py      # stratified sample, runs, per-case billing, reconciliation, budget guard, persistence
├── pareto.py     # dominance, frontier, paired bootstrap estimates, frontier probability, budget band
├── select.py     # lower-bound selection, naive comparison, cases-needed, paired comparison
├── exports.py    # JSON, CSV (configs, cases) and PNG
├── selftest.py   # planted-truth checks
└── cli.py        # configs | prompts | simulation | sweep | sweeps | frontier | export | selftest
```

## API (`/api/v1/finops-pareto`)

| method | path | |
| --- | --- | --- |
| GET | `/overview` | default configs, prompts, price book, simulation assumptions, live availability, latest sweep, self-test |
| GET / POST | `/sweeps` | list / run a sweep (409 while one is running; 422 for live without a key) |
| GET | `/sweeps/{id}` | configs with estimates and reconciliation, frontier, band, selection |
| GET | `/sweeps/{id}/select?target=&objective=` | re-selection without model calls |
| GET | `/sweeps/{id}/cases?show=split\|all_wrong\|failures&stratum=&wrong_for=` | paired per-case outcomes |
| GET | `/sweeps/{id}/frontier.json`, `frontier.csv`, `cases.csv`, `frontier.png` | exports |
| GET / POST | `/selftest`, `/selftest/run` | stored result / run it |

## UI (`/projects/finops-pareto`)

- **Frontier.** The sweep launcher, then the selection and the chart:
  - Selection, with a target and objective that re-select live; a naive-pick warning;
    cases-needed; the paired comparison.
  - The Pareto chart: hover for every number, a legend, and a table view.
  - Export buttons, and a banner on every simulated sweep.
- **Configs.** One row per config. Each row opens a sheet with the three-way bill and
  accuracy per stratum.
- **Cases.** Every case with every config side by side. Filter to cases where configs
  disagree, where all of them are wrong, or failures, and by stratum or "wrong for X".
- **Cost model.** The price book, the prompt texts and hashes, the selection rule, and the
  simulation's assumptions.
- **Self-test.** Run the checks and read the results.

## Limitations

- **The simulated frontier demonstrates the method; it ranks no real model.** Run with
  `--backend live` to measure.
- **Cases-needed is a planning figure.** It assumes the observed accuracy holds as the
  sample grows.
- **Cost is token cost only.** Infrastructure, retries outside the provider call and
  human review are not included.
- **Prompt caching is not modelled.** The answer prompts are well below the cacheable
  minimum, so caching would not apply to these configs. The price book carries
  cache-read and cache-write prices for live runs that use it.
- **The frontier uses mean cost per task.** Selection can instead minimise cost per
  correct task (`--objective cost_per_correct_task`).
- **Accuracy comes from the programmatic answer grader.** FREEFORM cases need the judge
  panel (Project 03); the golden dataset currently has none.

## Acceptance criteria

- [x] Selection uses the CI lower bound, not the point estimate (`selects_on_lower_bound`).
- [x] The frontier chart and table are exported as JSON, CSV and PNG (CLI `export`, API, UI buttons).
- [x] Costs come from provider usage × the price book, reconciled per run (three-way reconciliation; `reconciliation_catches_misbilling`).
