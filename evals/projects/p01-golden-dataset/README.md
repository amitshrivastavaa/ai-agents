# Project 01 — Golden Dataset & Baseline Engine

> **Build:** A 500-question graded dataset with PII scrubbing, contamination checks and stratified sampling that establishes a deterministic baseline score.
>
> **Shows:** Measures AI quality with math and rigorous data curation, not vibes.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/golden_dataset/
├── schema.py                    # Dataset manifest + per-case quality annotations (extends evalkit.schemas).
├── generate.py                  # Seeded case generators per category (procurement, compliance, extraction, analytics) with programmatic oracles.
├── pii.py                       # PII detector/scrubber: regex + checksum validators (Luhn, SSN, NPI, DEA no.), phone/email/address, reversible tokenisation with a salted vault.
├── contamination.py             # Contamination checks: n-gram (13-gram) overlap vs reference corpora, MinHash near-dup within dataset, canary-string probing of models.
├── sampling.py                  # Stratified sampling with Neyman/proportional allocation, deterministic per-stratum RNG, train/dev/test/holdout splits.
├── graders.py                   # Programmatic oracles per AnswerType (exact, numeric±tol, choice, set, structured).
├── baseline.py                  # Baseline engine: runs an agent over the holdout split, Wilson CIs per slice, writes a signed baseline manifest (dataset fingerprint + config hash + seed).
├── cli.py                       # `golden build | audit | baseline | diff`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Baseline pass rate with 95% Wilson CI (overall + per stratum)
- PII findings before/after scrub (target: 0 residual)
- Contamination rate (n-gram overlap, near-dup clusters)
- Stratum balance (max deviation from target allocation)

## Acceptance criteria

- [ ] `golden build --seed S` is byte-identical across runs and machines (fingerprint test)
- [ ] 500 cases, every stratum ≥ 30 cases, holdout ≥ 100
- [ ] Zero residual PII on the scrubber's red-team corpus; ≥ 99% recall on seeded PII
- [ ] Baseline re-run with same seed + agent reproduces identical score

## Interfaces

- **Library:** `import golden_dataset` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run golden-dataset --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/golden-dataset`.
- **UI:** `apps/web` route `/projects/golden-dataset`.
