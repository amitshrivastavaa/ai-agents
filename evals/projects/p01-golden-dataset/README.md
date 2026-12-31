# Project 01 — Golden Dataset & Baseline Engine

> **Build:** A 500-question graded dataset with PII scrubbing, contamination checks and stratified sampling that establishes a deterministic baseline score.
>
> **Shows:** Measures AI quality with math and rigorous data curation, not vibes.

**Status:** ready. The release `procurement-golden@1.0.0` (500 cases) is committed under
`src/golden_dataset/data/` and is byte-for-byte reproducible from its manifest.

## What it does

```
BuildConfig ──► allocate ──► generate ──► scrub PII ──► decontaminate ──► sample ──► split ──► audit ──► cases.jsonl + manifest.json
                (strata)     (seeded,      (typed        (exact, near-dup,  (keyed     (per
                             oracles)      placeholders)  reference 13-gram) hash)      stratum)
```

1. **Allocate** `size` across strata (category × difficulty) — equal, proportional or
   Neyman (from a pilot run's per-stratum pass rates), with a per-stratum minimum.
2. **Generate** an oversampled pool. Five generators mirror the agents in `agents/`:
   `compliance` (pass/warn/block under a six-rule policy), `dosage` (weight-based dose and
   volume), `ndc` (10→11-digit NDC normalisation), `po_extraction` (structured JSON from
   forms, emails and tables) and `spend` (totals, period change, supplier concentration).
   Every oracle is computed from the same scenario that is rendered into the prompt, in
   `Decimal`. Numeric scenarios that land on an exact rounding tie are resampled, so
   tolerances are half a unit of the requested precision; concentration questions keep
   every share ≥ 1 pp from the threshold.
3. **Scrub PII** — emails, phones, SSNs, payment cards (Luhn + IIN), NPIs (Luhn with the
   80840 prefix), DEA numbers (check digit), IPv4, street addresses, and cue-gated names,
   dates of birth and MRNs. Values become consistent typed placeholders (`[EMAIL_1]`). A
   case is rejected if its *oracle* contains PII or if scrubbing would remove evidence the
   oracle depends on. Builds use an ephemeral HMAC key; no original value or digest is
   persisted.
4. **Decontaminate** — exact duplicates; near duplicates by MinHash + LSH over word
   5-grams with exact Jaccard verification (shingles in > 5% of the pool are template
   boilerplate and ignored; pairs with identical answers merge at a lower threshold); and
   13-gram overlap with reference corpora (by default the agents' own source and docs),
   counting only n-grams that no other candidate shares. LSH banding is chosen per run so
   pairs at the lowest active threshold are found with ≥ 99.9% probability.
5. **Sample and split** in keyed-hash order per stratum, so adding candidates to one
   stratum never changes another's selection, and every split mirrors the strata mix.
6. **Stamp** a canary GUID into every case (`context._canary`), content-addressed ids
   (`<category>.<difficulty>.<digest>` — editing a case changes its id), and write the
   manifest: config + hash, fingerprint, SHA-256 of `cases.jsonl`, counts, PII and
   contamination reports, optional HMAC signature (`EVALKIT_SIGNING_KEY`).

Context keys starting with `_` are harness metadata and are never shown to agents
(`EvalCase.agent_context`).

## Module layout

```
src/golden_dataset/
├── config.py          # BuildConfig — the complete, hashed recipe
├── generators/        # one seeded generator per category, with programmatic oracles
├── pii.py             # detectors, validators, Scrubber, scan
├── pii_bench.py       # seeded recall/precision benchmark with decoys
├── contamination.py   # MinHash/LSH dedup, reference n-gram index, canary + probe
├── sampling.py        # allocation (equal/proportional/Neyman), stratified sample, splits
├── builder.py         # the pipeline above; serialisation
├── manifest.py        # DatasetManifest (+ signing, lineage)
├── repository.py      # locate/load datasets with integrity + signature verification
├── audit.py           # ten independent quality gates
├── ingest.py          # add externally authored cases as a new version, per-row gates
├── baseline.py        # deterministic baselines, persistence, paired diffs
├── cli.py             # golden-dataset …
└── data/procurement-golden/1.0.0/{cases.jsonl,manifest.json}
```

## CLI

```bash
uv run golden-dataset build [--size N --seed S --config overrides.json] [--release]
uv run golden-dataset reproduce procurement-golden@1.0.0   # rebuild and byte-compare
uv run golden-dataset audit procurement-golden             # exit 1 on any failed gate
uv run golden-dataset baseline --agent model:claude-opus-5-5 --split test
uv run golden-dataset baseline --agent oracle              # harness self-check: must be 100%
uv run golden-dataset diff <run-a> <run-b>                 # McNemar + bootstrap CI + per-stratum
uv run golden-dataset ingest procurement-golden sme.jsonl --version 1.1.0
uv run golden-dataset pii-bench --docs 2000                # exit 1 if recall < 0.99
uv run golden-dataset probe-canary --model claude-opus-5-5
```

Agent specs: `oracle`, `noisy:<rate>` (seeded wrong answers, for testing harnesses) and
`model:<model-id>[@<effort>]`. Baseline run ids hash the dataset fingerprint, agent spec,
split and seed, so re-running overwrites the same record; deterministic agents reproduce
byte for byte. Baselines default to the **test** split: dev is for iteration, and holdout
is kept for final or blind evaluation.

## API and UI

`/api/v1/golden/…` serves dataset lists, manifests, audits, paged and filterable cases,
baselines and diffs (read-only; building and running stay in the CLI, where changes are
reviewed and committed). **Holdout case contents are redacted** unless
`EVALKIT_EXPOSE_HOLDOUT=true`. Tampered files return `409`.

`/projects/golden-dataset` shows strata and splits, a case browser, baselines with
per-stratum Wilson intervals, a paired comparison, and the audit, PII and contamination
reports.

## Results (release 1.0.0)

| | |
|---|---|
| Cases | 500 across 15 strata (33–34 each), dev 105 · test 275 · holdout 120 |
| Candidates removed | 4 of 805 (near-duplicate same-answer dosage pairs); 0 reference hits |
| PII | 495 spans in 99 cases scrubbed; 0 residual |
| PII benchmark | recall 1.000, precision 1.000 on 2,000 seeded documents with decoys |
| Oracle baseline | 100% on test (95% CI 98.6–100%), as required |

No live-model baseline is committed: running one needs `ANTHROPIC_API_KEY`.

## Acceptance criteria

- [x] `build --seed S` is byte-identical across runs (`reproduce`, `test_release_is_reproducible`)
- [x] 500 cases, every stratum ≥ 30 cases, holdout ≥ 100
- [x] Zero residual PII; ≥ 99% recall on the seeded benchmark (`test_benchmark_meets_acceptance_bar`)
- [x] Baseline re-run with same seed + agent reproduces identical outcomes (`test_noisy_baseline_is_deterministic`)

## Known limitations

- Person names are detected only after a cue ("Contact:", "Patient", "Dr" …); free-text
  NER is out of scope. The PII benchmark uses this project's own formats, so its recall is
  an upper bound for real-world documents. Run the scrubber over a sample of real
  production text before relying on it.
- Reference-overlap checks are only as good as the reference corpora configured; add public
  benchmarks you care about to `reference_globs`.
- Generated cases are synthetic. Use `ingest` for SME-authored or production-mined cases,
  which pass the same gates.
