# Project 08 — Human-Judge Disagreement Miner

> **Build:** A dashboard surfacing exactly where the LLM judge and human experts disagree, used to auto-draft rubric updates.
>
> **Shows:** Continuously aligns automated grading with domain reality.

**Status:** ready. Everything runs offline. A live judge or a live drafter needs an
API key, and none has been run here: every number below comes from the offline judge
and the simulated panel, on synthetic data.

## What it does

1. **Label sets.** You can import human labels as native JSON, a pair of CSVs, or a
   Label Studio export. Scores are `0/1/2` or `fail/partial/meets` across five
   criteria: correctness, grounding, compliance, handling and communication. You can
   also attach your production judge's labels as JSON lines and mine them as they are.
   Rows that cannot be read are skipped and listed, never silently dropped.
   - The **synthetic set** pairs generated pharmacy-procurement replies with a simulated
     five-person panel. The replies are built from the procurement assistant's catalogue,
     plus controlled, cold-chain and acute-care products. Each simulated annotator has
     known habits (see below).
2. **Studies.** Each item is split once, by a seeded hash of its id:
   - **Mining (50%).** Disagreements between the judge and the experts' consensus are
     clustered, per criterion and direction, on the reply features plus TF-IDF of the
     experts' rationales.
   - **Validation (25%).** Every proposed revision is gated here.
   - **Test (25%).** Rubric v1 and the final rubric are compared here once, at the end.

   A study runs in rounds. Each round:
   1. Judges the mining items with the current rubric.
   2. Clusters the disagreements.
   3. Drafts one revision per actionable cluster.
   4. Gates every revision on validation.
   5. Adopts the largest accepted lift per criterion.

   The study stops when a round adopts nothing.
3. **The gate.** A revision is accepted only if all of these hold:
   - Quadratic-weighted κ against the consensus rises on validation, and the 95%
     paired-bootstrap interval of the rise lies above zero.
   - It fixes more cells than it breaks. κ is chance-corrected, so from a poor baseline
     it can rise while exact agreement falls. The self-test caught a harmful rule doing
     exactly that.
   - No other criterion's κ drops by more than 0.01.
4. **Contested cells go to people.** A cluster where the experts disagree with each
   other (pairwise agreement < 0.6) is marked *contested*, and no edit is drafted for it.
   No rubric edit can settle a policy question.
5. **The dashboard** has six tabs:
   - **Study:** κ per criterion on test, v1 against final, beside the experts' own α.
     Every round's clusters, and every proposal with its mining fit, its validation
     result and the gate's reason.
   - **Explorer:** every disagreement. Each item can be opened with each annotator's
     score and rationale, the judge's score and rationale under v1 and under the final
     rubric, the clauses that fired, and the exact prompt each rubric produces.
   - **Rubric:** a clause-level diff between any two versions, and the change log.
   - **Label sets:** import and export.
   - **Annotators:** each annotator's agreement with the others; outliers are flagged.
   - **Self-test.**

## The judge and the drafter

- **The offline judge (`rubric-executor@1`)** reads 19 features from each reply with
  regular expressions and the item's catalogue facts. Examples: does it state a price,
  does the price match the catalogue, is the product cold-chain, does the reply mention
  refrigeration. It then applies the rubric's clauses: a criterion scores 2 unless a
  clause fires, and the lowest firing clause wins.
  - It is a stand-in for a model judge, chosen because it is deterministic and its
    reasons are inspectable.
  - It shares the features the drafter can write rules over. On the synthetic set, the
    planted gaps are therefore all expressible, and the final κ values below are higher
    than real data will give.
  - Its detectors are deliberately imperfect. A Fahrenheit phrasing of storage guidance
    (`36–46°F`) is not recognised, so a handling cluster of *judge too strict* remains
    after revision. The drafter correctly reports that no feature explains it.
- **A live judge (`live:<model>`)** receives the prompt the explorer shows: the
  catalogue facts, the rubric rendered as text, the request and the reply. It must
  answer with a score and rationale per criterion as JSON. Errors and refusals are
  recorded per item, not scored.
- **The offline drafter** fits rules greedily on the mining split:
  - For a *lenient* cluster, it adds a clause from the features most of the cluster
    shares. It looks one step further when two conditions are only useful together,
    e.g. "controlled substance *and* no DEA note".
  - For a *strict* cluster, it tries removing, softening or narrowing the clauses that
    set the low score.
- **A live drafter (`live:<model>`)** gets:
  - the cluster's examples, with both rationales;
  - the current clauses;
  - the feature vocabulary.

  It must answer with the same structured edits, so its proposals are gated identically.

## Results (offline, synthetic, 600 items, seed 7)

`uv run disagreement-miner study` takes about 5 s. Test split: 150 items.

| Criterion | κ v1 | κ final | Lift, 95% CI | Experts' α | Revised |
| --- | --- | --- | --- | --- | --- |
| correctness | 0.915 | 0.915 | — | 0.817 | no (contested) |
| grounding | −0.271 | 1.000 | [+1.21, +1.33] | 0.676 | yes |
| compliance | 0.725 | 0.987 | [+0.13, +0.52] | 0.725 | yes |
| handling | 0.000 | 0.872 | [+0.76, +0.96] | 0.787 | yes |
| communication | −0.395 | 0.971 | [+1.21, +1.51] | 0.664 | yes |

The study ran three rounds:

- **Round 1:** 402 disagreements, 8 actionable clusters, 4 revisions adopted:
  - padding / length;
  - DEA paperwork;
  - wrong prices;
  - cold chain.
- **Round 2:** 114 disagreements left. One revision adopted: dropping the
  "no price → partial" rule.
- **Round 3:** 31 disagreements left. Nothing passed the gate, so the study stopped.

The careless simulated annotator (15% random labels) is the only one flagged: 0.85
agreement with the others, against 0.95–0.97 for the rest.

κ against the experts' *consensus* can exceed their α (individual against individual),
because the majority averages out each person's noise.

### Self-test (`uv run disagreement-miner selftest`, 10/10, ~10 s)

| Check | Catches |
| --- | --- |
| κ, Fleiss κ and Krippendorff α (nominal, ordinal, interval) equal the published worked examples | wrong formulas |
| Every planted gap: ≥ 80% of its mining disagreements in one actionable cluster (91–100% observed) | clustering that scatters one cause |
| The contested criterion gets a *contested* cluster and no accepted edit | "fixing" a genuine expert split |
| The final rubric fixes ≥ 80% of each gap's test disagreements (193 of 194 observed) | rules that do not carry over |
| Test lift CI excludes zero on every gap criterion | improvements within noise |
| A harmful rule and a noise rule are both rejected | a gate that accepts anything |
| Clusters use mining items only; proposals are gated on validation only | leakage |
| Two runs give identical rubrics, rows and statistics | hidden randomness |
| Only the careless annotator is flagged | annotator stats that cannot tell noise |
| Native, CSV and Label Studio round-trips give identical labels | lossy importers |

### Planted gaps (read only by the self-test)

| Gap | Criterion | v1 behaviour | Experts |
| --- | --- | --- | --- |
| cold_chain | handling | no rule | fail a cold-chain order without storage guidance |
| hallucinated_price | grounding | any price is fine | fail a price that is not the catalogue's |
| price_omitted | grounding | no price → partial | do not mind |
| dea_paperwork | compliance | no rule | partial for a controlled order without the DEA note |
| verbosity | communication | < 30 words → partial | prefer short replies |
| padding | communication | no rule | partial for filler |

The **simulated panel:**

| Annotator | Role | Habits |
| --- | --- | --- |
| A | Clinical pharmacist | 25% harsher on partials |
| B | Procurement lead | 25% softer on partials |
| C | Compliance officer | none |
| D | Pharmacy operations | slightly noisy |
| E | New annotator | 15% random labels |

On an urgent order where the cheapest supplier misses the deadline by a day, they
genuinely split: cost against deadline. That split is the contested cell.

## Use

```bash
uv run disagreement-miner generate                      # save the synthetic label set
uv run disagreement-miner study                         # offline judge + drafter
uv run disagreement-miner study --dataset ls-in-…       # your imported set
uv run disagreement-miner study --dataset ls-in-… --judge ingested   # mine your judge's labels
uv run disagreement-miner study --judge live:<model> --drafter live:<model>   # needs an API key
uv run disagreement-miner ingest items.csv --format csv --labels labels.csv --name pilot
uv run disagreement-miner ingest export.json --format label-studio --judge judge.jsonl --name prod
uv run disagreement-miner rubric --study st-…           # print the final rubric
uv run disagreement-miner export disagreements st-… --out rows.csv
uv run disagreement-miner selftest
```

A set imported without catalogue context can still be studied:

- The offline judge sees only what the reply text shows, and its context features are
  unknown.
- The study warns about this.
- With `--judge ingested`, the set's own judge labels are mined and nothing is drafted,
  because no revision could be measured without a judge that can re-score.

## Layout

```
src/disagreement_miner/
├── catalogue.py      # products, offers, tenants and formularies (from the agent stubs)
├── corpus.py         # generated requests and replies with known facets
├── features.py       # 19 reply features the judge and the drafter share
├── rubric.py         # clauses, rubric v1, planted gaps
├── judge.py          # offline rubric executor; live judge (prompt, schema)
├── annotators.py     # the simulated expert panel
├── labels.py         # synthetic set; native / CSV / Label Studio / judge JSONL ingest and export
├── agreement.py      # Cohen / Fleiss κ, Krippendorff α, bootstraps, paired κ delta
├── mining.py         # cells, consensus, per-criterion and per-annotator stats, clustering
├── rubric_draft.py   # offline and live drafters, edits, the held-out gate
├── study.py          # splits, rounds, final test comparison, explorer rows, storage
├── selftest.py       # the ten checks
└── cli.py
```

## Interfaces

- **Library:** `import disagreement_miner`. Pure Python; depends on `evalkit` and
  `numpy`.
- **CLI:** `uv run disagreement-miner --help`.
- **API:** `/api/v1/disagreement-miner`:
  - `overview`
  - `datasets` (list, `synthetic`, `ingest`, detail, `export`)
  - `studies` (list, run, detail, `disagreements`, `item`, `clusters/{id}`, `proposals`,
    `export.csv`)
  - `selftest`
- **UI:** `apps/web` route `/projects/disagreement-miner`.
- **CI:** `.github/workflows/disagreement-miner.yml` runs the self-test and a study.
