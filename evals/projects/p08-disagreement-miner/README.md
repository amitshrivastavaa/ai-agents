# Project 08 — Human-Judge Disagreement Miner

> **Build:** A dashboard surfacing exactly where the LLM judge and human experts disagree, used to auto-draft rubric updates.
>
> **Shows:** Continuously aligns automated grading with domain reality.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/disagreement_miner/
├── labels.py                    # Human label ingestion (CSV/JSON/annotation-tool export) with annotator ids and confidence.
├── mining.py                    # Disagreement mining: judge↔human and human↔human, clustering of disagreement cases by embedding/topic and rubric criterion.
├── rubric_draft.py              # LLM-drafted rubric revisions from disagreement clusters, with before/after κ on held-out labels (no revision ships without measured lift).
├── cli.py                       # `miner ingest | mine | draft-rubric`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Disagreement rate by criterion
- Judge↔human κ before/after rubric revision
- Cluster coverage

## Acceptance criteria

- [ ] Dashboard lists the exact prompts of disagreement with both rationales side by side
- [ ] Rubric drafts are evaluated on held-out labels before being proposed

## Interfaces

- **Library:** `import disagreement_miner` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run disagreement-miner --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/disagreement-miner`.
- **UI:** `apps/web` route `/projects/disagreement-miner`.
