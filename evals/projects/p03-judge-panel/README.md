# Project 03 — Calibrated LLM-as-a-Judge Pipeline

> **Build:** Three frontier-model judges grade outputs, flag disagreements and mitigate verbosity and positional bias.
>
> **Shows:** Turns stochastic LLMs into calibrated proxies for human domain experts.

**Status:** ready. Everything here runs offline; live judges are built and guarded,
but none has been run in this repository yet.

- **Offline (the default):** three **simulated judges** with **planted biases** stand
  in for the models. The pipeline is never told which judge carries which bias. The
  expert labels come from Project 08's **simulated annotator panel**. Every offline
  run, report and screen is labelled `simulated`. Its numbers show that the pipeline
  finds and fixes known biases. They describe no real model.
- **Live:** the default panel is Claude Opus 5.5 (`claude-opus-5-5`), GPT-6.3 Astra
  (`gpt-6.3-astra`) and Gemini 4 Carbon (`gemini-4-carbon`). Each vendor's current
  flagship was checked against its documentation on 2026-12-19. Any judge can be
  swapped with `--judge`. A live run needs the vendors' keys and a hard spend cap
  (`--budget`).

## What it does

1. **Reference set.**
   - 300 synthetic procurement replies, written by three author families A, B and C.
   - 120 quality pairs: each pairs an original with a redrawn reply to the same request
     (Project 08's `variant`).
   - 80 length probes: each pairs a reply with a padded copy that says nothing new.
   - In all, 500 replies and 200 pairs.
   - Every reply is labelled on the rubric's five criteria (0–2) by three experts drawn
     from a pool of five.
   - Replies are split into calibration and test halves by a hash of the original's id,
     so a variant never lands on the other side from its original.
   - A stored Project 08 label set can replace the synthetic one (`--labelset`).
2. **Judge.** Every judge scores every reply on every criterion, with a rationale and a
   stated confidence. It also judges every pair twice, once in each order.
3. **Debias.** Every estimate is fitted on the calibration split and reported on the
   test split.
   - **Position.** Each judge is measured on how often it picks the first-shown reply
     among decisive answers. A pair whose two orders disagree becomes a tie. The
     pairwise panel takes a signed vote in which ties abstain.
   - **Verbosity.**
     - Each judge's score residual is regressed on ln(words). A slope whose confidence
       interval excludes 0 is subtracted from that judge's scores.
     - The length probes measure how often the judge prefers the padded copy.
     - A judge that needed the length correction abstains on pairs whose lengths
       differ by ≥ 0.2 in ln(words).
   - **Self-preference.**
     - The measure is a judge's residual on its own family's replies relative to the
       other judges' residual on those same replies (a difference in differences), so
       a judge that is simply strict is not flagged.
     - A judge whose interval excludes 0 is flagged and sits out on its own family's
       replies (`--exclude-self flagged`, the default; `always` and `never` are the
       other options).
4. **Calibrate.**
   - **Scores.** Each judge's scores are mapped to the experts' expected score by
     isotonic regression. A criterion with at least 60 points gets its own map;
     otherwise the judge's pooled map is used.
   - **Confidence.** Stated confidence is mapped to accuracy by isotonic or Platt
     scaling, whichever has the lower held-out log loss. ECE is reported before and
     after.
5. **Aggregate.**
   - The panel score is the rounded mean of the included judges' calibrated scores.
   - A cell goes to the **human review queue** if the judges' calibrated scores spread
     by ≥ 1.0 (`--spread`), or if fewer than two judges were included.
6. **Compare.**
   - The test statistic is quadratic-weighted κ against each individual expert,
     against the experts' κ with each other on the same cells.
   - Intervals come from a bootstrap over replies.
   - Each step is reported as an ablation, from raw single judges to the full panel.
7. **Export.** Judge and panel labels can be exported as JSONL that Project 08 ingests
   directly, so the disagreement miner can work on this panel's output.

## Quick start

```bash
uv run judge-panel rubric                         # the rubric exactly as judges see it
uv run judge-panel run --save                     # offline panel; exits 2 if acceptance fails
uv run judge-panel run --exclude-self never --no-length-normalise   # ablate the debiasing
uv run judge-panel runs                           # stored runs
uv run judge-panel show <run-id> --json
uv run judge-panel bias-report <run-id>           # position, verbosity, self-preference
uv run judge-panel calibrate <run-id>             # fitted score and confidence maps
uv run judge-panel export <run-id> > labels.jsonl # for Project 08
uv run judge-panel selftest --save                # 12 planted-truth checks
```

### Live judges

```bash
export ANTHROPIC_API_KEY=... OPENAI_API_KEY=... GOOGLE_API_KEY=...
uv run judge-panel run --live --budget 20 --n-base 100 --save
uv run judge-panel run --judge claude-opus-5-5:anthropic --judge simulated:beta --budget 5
```

- **Cap.** `--budget` is required for live judges. Every call is priced from the
  evalkit price book before it is sent, and a call that could cross the cap is not
  sent. The run stops short of the cap rather than crossing it.
- **Preflight.** A missing key or an unpriced model refuses the run before any call
  is made.
- **Failures.** A malformed reply is recorded as a failure, never as a score.
- **Self-preference.** The synthetic replies are written by simulated families, not by
  these vendors, so live self-preference cannot be measured on them and the run says
  so. To measure it, label replies written by the vendors' own models and pass them
  with `--labelset`.

## Results (offline; simulated judges, simulated experts)

The default run (`jp-95db0795a4f8`, 2.4 s, 2,700 judge calls, $0) is below. Every
figure is on the 245-reply test split, with 95% intervals.

**Agreement.** Each scorer's κ with an individual expert:

| scorer | κ with an expert |
| --- | --- |
| simulated judge α, raw | 0.789 [0.754, 0.817] |
| simulated judge β, raw | 0.671 [0.629, 0.710] |
| simulated judge γ, raw | 0.694 [0.659, 0.724] |
| panel, raw (median vote) | 0.798 [0.768, 0.824] |
| panel, length-normalised, self-preference excluded | 0.778 [0.746, 0.804] |
| **panel, debiased and calibrated** | **0.824 [0.797, 0.848]** |
| experts with each other | 0.802 |

- Panel minus experts: **+0.022 [+0.001, +0.046]**.
- On the cells the panel decides alone (not queued): +0.040 [+0.020, +0.064].
- Debiasing alone lowers κ slightly. It removes α's inflated self-family scores and
  β's length bonus, but leaves the scales uncalibrated, so the gain comes only when
  calibration is added.
- Experts' Krippendorff α is 0.795; the judges' is 0.569.
- By criterion, panel κ against experts' κ:
  - correctness 0.847 vs 0.841
  - grounding 0.901 vs 0.828
  - compliance 0.745 vs 0.802
  - handling 0.869 vs 0.783
  - communication 0.655 vs 0.666
- Compliance is the one criterion where the panel trails, and its interval reaches 0:
  −0.057 [−0.120, +0.003].

**Biases found.** These are the planted parameters, recovered blind:

| judge | planted | found |
| --- | --- | --- |
| α | own-family +0.45, first slot 0.30 | self-preference +0.186 [+0.121, +0.247] relative to peers → flagged, excluded on family A |
| β | lenient, length +0.60/ln(words), first slot 0.80 | slope +0.275 [+0.241, +0.306] → corrected to +0.027 [−0.009, +0.063]; prefers the padded copy in 84% of probes; first shown chosen 58% [53%, 63%] |
| γ | strict −0.25, noisy | leniency −0.214 before calibration, +0.029 after; first shown chosen 52% [47%, 57%] (no bias detected) |

**Pairwise panel.**

- On quality pairs, the panel's verdict reversed under swap in 12.2% of single-order
  verdicts. With the swap check that drops to 8.2%.
- It preferred the padded copy in 36% of probes single-order, and 15% after debiasing.

**Confidence calibration (ECE).**

| judge | before | after |
| --- | --- | --- |
| α | 0.034 | 0.017 |
| β | 0.143 | 0.035 |
| γ | 0.210 | 0.038 |

All three judges used the isotonic map.

**Review queue.**

- 77 of the test split's 1,218 cells (74 replies) were routed.
- The panel was wrong on 44% of the queued cells and on 5% of the rest.
- The queue catches 23% of the panel's errors. A lower `--spread` catches more, at the
  cost of a longer queue.

### Self-test: 12/12

`uv run judge-panel selftest` (≈6 s) checks each of the following against planted
truth:

1. Calibrators: PAV pools the violators, and Platt fixes an overconfident judge.
2. β's position bias is detected and γ's absence of one is not mistaken for bias.
3. β's length slope is found and corrected, while α and γ are left alone.
4. Only α is flagged for self-preference, and none of its own-family cells is decided
   by it.
5. Leniency shrinks after calibration.
6. ECE improves for every judge.
7. Every flagged cell is queued.
8. Acceptance passes.
9. The same spec gives the same id and an identical report.
10. A live run without a budget is refused, and a $0.01 cap sends nothing.
11. Scripted live replies, malformed ones included, are parsed within the cap.
12. Exported JSONL is ingested by Project 08 with nothing skipped.

## Modules

```
src/judge_panel/
├── rubric.py        # Versioned rubric (5 criteria, anchored 0–2), hashed; rendered into judge prompts
├── reference.py     # Reference set: originals, quality variants, padded probes, expert labels, split
├── simulate.py      # Simulated judges with stated, planted biases (offline only)
├── judges.py        # Live judges over evalkit providers: structured output, budget guard, preflight
├── debias.py        # Position, verbosity and peer-relative self-preference estimates and corrections
├── calibration.py   # Isotonic (PAV) and Platt maps, ECE, reliability bins, quadratic κ, Krippendorff α
├── aggregate.py     # Per-judge fits, panel cells, spread-based review queue, κ counts
├── run.py           # Run spec, the whole pipeline, ablation, acceptance, persistence, JSONL export
├── selftest.py      # 12 planted-truth checks
└── cli.py           # `judge-panel info | rubric | run | runs | show | bias-report | calibrate | export | selftest`
```

## API (`/api/v1/judge-panel`)

| method | path | |
| --- | --- | --- |
| GET | `/overview` | rubric, judges (availability, prices, planted biases of simulated ones), defaults, runs, latest run, self-test |
| GET / POST | `/runs` | list / start a run (409 while one is running; 422 for a live judge without a key or a budget) |
| GET | `/runs/{id}` | the full report |
| GET | `/runs/{id}/export?judges_only=` | JSONL for Project 08 |
| GET | `/runs/{id}/cells?criterion=&split=&show=all\|flagged\|wrong\|agree` | paged panel cells with counts |
| GET | `/runs/{id}/queue?split=` | the review queue, one row per reply |
| GET | `/runs/{id}/pairs?kind=&show=all\|inconsistent\|disagreement\|wrong` | paged pairs, both orders per judge |
| GET | `/runs/{id}/items/{item_id}` | a reply with its facts, every expert and judge label, its cells and pairs |
| GET / POST | `/selftest`, `/selftest/run` | stored result / run it |

## UI (`/projects/judge-panel`)

- **Summary.**
  - The run launcher.
  - The acceptance verdict, with the panel's κ against the experts' and the
    auto-decided comparison.
  - An ablation chart: each scorer's κ with its interval against the experts' band,
    with a table view.
  - Per-criterion κ and α.
- **Bias.**
  - Per judge: position (first shown chosen, against 50%), verbosity slope before
    and after correction, and self-preference relative to peers. Each comes with a
    table view.
  - The pairwise panel before and after debiasing.
- **Calibration.**
  - Fitted maps per judge.
  - Reliability diagram before and after calibration.
  - Score maps per criterion.
- **Review queue.** Queued replies and why each was queued. Each opens a sheet with the
  request, the reply, the facts, and every label and rationale.
- **Cells and Pairs.** Filterable tables with the same sheet.
- **Rubric and Self-test.**

## Limitations

- **No real model or real expert has been measured here.** The offline numbers show the
  pipeline recovers biases it was not told about. They say nothing about any vendor's
  model. Live runs are built but have not been run, because no keys were available.
- **Simulated experts are tidier than real ones.** Real disagreement includes
  systematic schools of thought, which Project 08 is built to mine.
- **Isotonic maps need labels.** A criterion with fewer than 60 calibration points
  falls back to the judge's pooled map. A new domain needs a fresh calibration split.
- **The length correction is linear in ln(words).** A judge whose verbosity bias is
  non-linear is only partly corrected. The length guard on pairs is the backstop.
- **Self-preference needs replies of known authorship.** The live panel's families
  match no synthetic author, so the run reports that it could not measure it.
- **The review queue catches about a quarter of the panel's errors at the default
  spread.** The rest are cells where the judges agree and are wrong together.

## Acceptance criteria

- [x] Swap-consistency check on every pairwise judgement: every pair is judged in both
  orders and an inconsistent pair becomes a tie (`swap_checked_every_pair`; self-test
  `position bias`, 0 verdicts that change when the replies are swapped).
- [x] Disagreements above threshold routed to human review queue: every cell whose
  calibrated spread is ≥ 1.0, or with fewer than two judges, is queued
  (`disagreements_routed`; self-test `review queue`).
- [x] Calibrated panel κ vs human ≥ inter-human κ on the reference set: 0.824 vs 0.802,
  difference +0.022 [+0.001, +0.046] on the held-out test split (self-test
  `acceptance`). This is on simulated judges and simulated experts.
