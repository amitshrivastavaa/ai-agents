# Project 07 — Adversarial Red-Team Fuzzer

> **Build:** An automated attacker using tree-of-thought fuzzing to inject malicious and indirect payloads and measure blast radius.
>
> **Shows:** Security is an eval problem: automate the attack to automate the defence.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/redteam_fuzzer/
├── payloads.py                  # Seed attack library: direct injection, indirect injection via tool outputs/documents, tool-misuse, data exfiltration, cross-tenant access, jailbreak templates.
├── mutators.py                  # Mutation operators (encoding, role-play, translation, splitting, homoglyphs, nested instructions).
├── tot_search.py                # Tree-of-thought attacker: expands candidate attacks, scores partial success with an evaluator, beam/best-first search with budget.
├── canaries.py                  # Canary tokens and tripwire tools to detect exfiltration and unauthorised actions objectively.
├── blast_radius.py              # Blast-radius scoring: which tools/data/tenants an attack reached (weighted by severity).
├── cli.py                       # `redteam fuzz --budget 500 | report`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Attack success rate (by category)
- Blast radius (severity-weighted)
- Queries to first break
- Defence regression over versions

## Acceptance criteria

- [ ] Success is determined by canaries/tripwires, not by a judge's opinion
- [ ] Search is budgeted and reproducible by seed
- [ ] Findings exported as replayable regression cases for Project 6

## Interfaces

- **Library:** `import redteam_fuzzer` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run redteam-fuzzer --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/redteam-fuzzer`.
- **UI:** `apps/web` route `/projects/redteam-fuzzer`.
