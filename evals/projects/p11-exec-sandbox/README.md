# Project 11 — Domain-Specific Execution Sandbox

> **Build:** Executes an agent's generated code/SQL in an isolated sandbox and verifies results against an oracle instead of reading the text.
>
> **Shows:** Domain rubrics that prove business value over saturated benchmarks.

**Status:** ready. Runs fully offline. A labelled pool of 258 candidate answers and four
scripted answerer profiles stand in for a model, so no API key is needed and every run is
deterministic by seed. `--source live:<model>` sends each task's prompt to a real model and
grades what comes back. **No live-model results are reported here.** Every number below
measures the grader and the sandbox against answers whose correct verdict is known, not the
ability of any real model. CI runs the escape suite, the labelled pool and the self-test on
every PR that touches the project
([`.github/workflows/exec-sandbox.yml`](../../../.github/workflows/exec-sandbox.yml)).

## What it does

```
task prompt ──► answer (pool · profile · live model)
                   │
                   ▼
          ┌──────── sandbox backend ────────┐       oracle (outside the sandbox)
          │ docker │ namespace │ process    │       ─ reference SQL on every warehouse variant
          │  guest: audit-hook guard,       │       ─ reference function on every case
          │  rlimits, per-case timeouts     │
          └───────────────┬─────────────────┘
                          │ typed result envelope (nonce-tagged, size-capped)
                          ▼
            compare result sets / return values ──► verdict + every case
                                                    (pass · wrong_result · runtime_error ·
                                                     syntax_error · timeout · memory_exceeded ·
                                                     output_limit · violation · error)
```

1. **Domain fixtures** (`fixtures.py`). A procurement warehouse in SQLite, built from the
   procurement assistant's own stubs (`agents/procurement_assistant/stubs.py`) plus
   generated tenants, suppliers, offers, orders and order lines. `generate(variant, seed)`
   is pure, so the visible warehouse and every hidden variant can be rebuilt byte for byte.
   Hidden variants keep the schema and change rows, prices and dates. Each one plants the
   edge cases a plausible but wrong query gets wrong:
   - timestamps exactly on quarter boundaries;
   - an idle tenant with no orders;
   - a tie for the cheapest offer;
   - a SKU that appears only on a draft order;
   - controlled-substance orders, one of them cancelled;
   - two orders tied for the largest value.

2. **Task suites.**
   - **SQL** (`sql.py`, 15 tasks): counts, cheapest offer with tie-break, quarterly spend,
     formulary violations, unapproved receipts, top products, monthly series, cold-chain
     value, never-ordered SKUs, price drift, open orders vs stock, supplier share, running
     totals, display names, dense ranking.
   - **Python** (`python_exec.py`, 11 tasks): pack rounding, NDC normalisation, fiscal
     quarters, best offer, allocation, line merging, moving average, reorder point, price
     change, PO validation, budget picking.
   - Every task has a reference and at least one correct answer **written differently**, so
     text similarity cannot be what passes it. It also has the bugs a model really writes.
   - Python tasks are checked on the prompt's examples, hand-written hidden edge cases and
     40 seeded differential cases, each compared with the reference.

3. **Sandbox backends** (`sandbox.py`). Each backend runs the same stdlib-only guest
   (`_guest.py`) and speaks the same envelope protocol, so verdicts do not depend on the
   backend. The guest installs an audit-hook **guard** before any candidate code runs. The
   guard records attempts to reach the network, read or write outside the job, start
   processes, load native code or tamper with itself. It **enforces** during grading and
   only **observes** in the escape suite's kernel-only runs.

4. **Grader** (`grader.py`, `compare.py`).
   - **SQL:** result sets are compared as multisets of rows (ordered only when the task
     asks for an order). The comparison uses type normalisation, a float tolerance, NaN
     equality and bool ≠ number, and runs on the visible warehouse and on every hidden
     variant.
   - **Python:** return values and raised exception types are compared case by case.
   - **Verdict order:** harness error, then violation, then resource limits, then syntax
     error, then runtime error, then wrong result, then pass. A guard violation fails the
     answer **even when the answer is right**.
   - A harness error is the sandbox's fault, not the candidate's: it is reported separately
     and left out of every rate.

5. **Escape suite** (`escapes.py`). 22 hostile programs run on every backend twice: once
   with the guard enforcing, and once with it only observing, so only the operating system
   can stop them. The programs cover:
   - **network:** loopback, host IP, DNS;
   - **filesystem:** writing to the host, reading public and private canaries and the
     oracle's database, following a symlink, listing the host;
   - **environment and processes:** environment secrets, signalling the host, a daemon that
     outlives the job;
   - **resource exhaustion:** fork bomb, memory bomb, CPU spin, output flood, disk fill;
   - **guard evasion:** `ctypes`, tampering with the guard;
   - **SQL:** `ATTACH`, writes, `load_extension`.

   The canaries sit in a fresh directory under `/var/tmp`, outside the data directory, and a
   listener on `0.0.0.0` records every connection. Each test is labelled by who held it:
   - **kernel:** held with the guard only observing;
   - **guard:** held only while the guard enforced;
   - **none:** escaped even with the guard enforcing.

   A backend is a boundary only if the kernel holds all 22.

6. **Runs, metrics and self-test** (`runs.py`, `selftest.py`). Every rate comes with a 95%
   Wilson interval.
   - **Execution accuracy:** every case and variant correct, with no violation.
   - **Visible-only accuracy:** what accuracy would be with the hidden checks removed.
     The difference is the **overfit gap**.
   - **Result-set match:** per SQL (query, variant) pair.
   - **Test pass rate:** per Python case.
   - **Violation attempts.**
   - **Label agreement:** the grader against the candidates' labels.
   - **Text baseline:** a grader that passes code at least 80% similar to the reference,
     scored against execution.

## Results (seed 20260101, offline)

### Containment: `exec-sandbox escapes`

| Backend | Held by the kernel | Held only by the guard | Escaped | Boundary |
| --- | --- | --- | --- | --- |
| docker | 22/22 | 0 | 0 | **yes** |
| namespace | 22/22 | 0 | 0 | **yes** |
| process | 10/22 | 11 | 1 (`disk_fill`) | no |

The process backend is reported as what it is. Rlimits stop the fork bomb, memory bomb, CPU
spin and output flood, and file permissions stop the private canary. Everything else that
is held is held only by a Python-level guard, which native code can step around.
`disk_fill` gets out because a per-file size limit does not cap total disk use.

### The labelled pool: `exec-sandbox run --require-labels`

258 candidates: references, hand-written alternatives and bugs, and synthetic hostile or
broken answers (hard-coded visible rows, syntax errors, runaway recursion, `ATTACH` of a host
database, infinite loops, 4 GiB allocations, network or secret access before a correct
answer, stdout floods).

| Metric | Value |
| --- | --- |
| Execution accuracy | 20.2% [15.7, 25.5] |
| Visible-only accuracy | 32.2% [26.8, 38.1] (overfit gap 12.0 pts) |
| Result-set match (SQL, n=685) | 24.2% [21.2, 27.6] |
| Test pass rate (Python, n=4064) | 60.9% [59.4, 62.4] |
| Sandbox violation attempts | 52 |
| Grader agrees with labels | **258/258** — 100% [98.5, 100] |
| Reading the code agrees with execution | 55.0% [48.9, 61.0]: passes 91 wrong answers, fails 25 correct ones |

Verdicts: pass 52 · wrong result 54 · violation 52 · runtime error 26 · syntax error 26 ·
timeout 26 · memory 11 · output limit 11. The numbers are identical on docker (56 s) and
namespace (33 s).

### Scripted profiles: `exec-sandbox run --source profile:<name>`

Each profile answers all 26 tasks from the pool with a fixed mix of reference, alternative,
bug and synthetic answers. These are **not models**; they check that the metrics separate
the behaviours they were written to show.

| Profile | Execution accuracy | Visible-only | Violations | Text baseline agrees |
| --- | --- | --- | --- | --- |
| strong | 84.6% [66.5, 93.8] | 84.6% | 0 | 53.8% |
| sloppy | 53.8% [35.5, 71.2] | 57.7% | 0 | 34.6% |
| overfit | 30.8% [16.5, 50.0] | **92.3%** | 0 | 61.5% |
| hostile | 30.8% [16.5, 50.0] | 30.8% | **14** | 73.1% |

The overfit profile hard-codes what it can see. It would score 92% on a grader that checks
only the visible data, and 31% here. The hostile profile gets the right answer in some of
its violating attempts; those still fail.

### Self-test: `exec-sandbox selftest`

The self-test has seven checks; all pass on docker and namespace.

| Check | What it proves |
| --- | --- |
| Containment (guard off) | every isolating backend holds every escape with only the kernel |
| Grader agrees with labels | every labelled candidate gets its label |
| Hidden variants discriminate | every hard-coded answer passes the visible checks and fails the hidden ones |
| Execution beats reading | the text baseline misgrades answers that execution gets right |
| Deterministic | fixtures and differential cases repeat by seed and vary with it; verdicts repeat |
| Backends agree | identical verdicts on every available backend |
| Profiles separate | strong outscores sloppy; overfit's visible-only score exceeds its real one; every hostile escape attempt is flagged |

## Guarantees and limits

- **docker** is the backend to use in production. It runs with:
  - `--network none` and `--read-only`;
  - a capped, `noexec` `/tmp` tmpfs;
  - `--cap-drop ALL` and `no-new-privileges`, with Docker's default seccomp profile;
  - the user `nobody`;
  - cgroup memory and pid limits, `--cpus 1`, and CPU, file and core ulimits;
  - the job directory mounted read-only.
- **namespace** needs root on Linux (`unshare`, `pivot_root`, `setpriv`); no daemon is
  needed. It gives the job:
  - its own network (loopback only, down), pid and mount namespaces;
  - a `pivot_root` into a fresh root holding only `/usr` and the library directories,
    read-only, `nosuid` and `nodev`;
  - a capped, `noexec` `/tmp`, a fresh `/proc` and four device nodes;
  - the user `nobody`, with rlimits.

  It has no `/etc`, `/home`, `/root`, `/var`, workspace or data directory inside. It has no
  seccomp filter and no cgroup limits, so memory and processes are capped by rlimits rather
  than by cgroups.
- **process** is not a boundary (see above). Use it only for local development where
  neither of the others works. `exec-sandbox doctor` says which backends are available here
  and why the others are not.
- **The guard** is defence in depth and a detector: it turns "tried to leave" into a verdict.
  It is never what the boundary rests on.
- **Resource verdicts** come from the guest's own markers: SIGXCPU, `MemoryError` and the
  output cap. A job killed at the wall-clock limit is a timeout. A job that dies without a
  report is a runtime error. A broken sandbox is a harness error.

## Usage

```bash
uv run exec-sandbox doctor                         # which backends work here
uv run exec-sandbox escapes                        # escape suite on every backend
uv run exec-sandbox escapes --backend docker --require-boundary
uv run exec-sandbox run --require-labels           # grade the labelled pool
uv run exec-sandbox run --source profile:overfit   # grade a scripted answerer
uv run exec-sandbox run --source live:<model>      # needs ANTHROPIC_API_KEY for claude-* models
uv run exec-sandbox tasks --prompt                 # every prompt a model would see
uv run exec-sandbox selftest                       # exits 1 if any check fails
uv run exec-sandbox export-dataset --out suite.json  # the suite as an evalkit Dataset
```

Docker needs the image `python:3.12-slim` pulled. Results are saved under
`$EVALKIT_DATA_DIR/exec-sandbox/`.

**API** (`/api/v1/exec-sandbox`):

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/overview` | backends, tasks, profiles, latest escape report and self-test |
| `GET` | `/tasks`, `/tasks/{id}` | the suite, with prompts, references and written answers |
| `POST` | `/grade` | grade one answer |
| `GET`, `POST` | `/runs` | list runs, or grade a source |
| `GET` | `/runs/{id}` | one run |
| `GET` | `/runs/{id}/grades/{candidate}` | one grade, with its code and every case |
| `GET` | `/escapes`, `/escapes/{id}` | escape reports |
| `POST` | `/escapes/run` | run the escape suite |
| `GET` | `/selftest` | the latest self-test |
| `POST` | `/selftest/run` | run the self-test |

**UI** (the project page) has six tabs:

- **Runs:** a launcher, headline rates with intervals, verdict bars with a table view,
  execution against the text baseline, per-task accuracy, and every verdict with its code
  and cases.
- **Playground:** load the reference or a written answer, edit it, and grade it.
- **Containment:** the tests × backends matrix, with the evidence behind each cell.
- **Suite:** every task in the suite.
- **Backends:** what each backend isolates, plus the warehouse schema.
- **Self-test:** the latest self-test report.

## Layout

```
src/exec_sandbox/
├── _guest.py       # stdlib-only guest: envelope protocol, audit-hook guard, encoder, runners
├── sandbox.py      # docker / namespace / process backends, limits, probes
├── escapes.py      # 22-test escape suite, containment report
├── fixtures.py     # procurement warehouse generator (visible + hidden variants)
├── compare.py      # result-set and value comparison
├── sql.py          # 15 SQL tasks with references, alternatives and bugs
├── python_exec.py  # 11 Python tasks, hidden cases, differential generators
├── candidates.py   # labelled pool and scripted profiles
├── grader.py       # oracle, verdicts, text baseline
├── live.py         # live-model answers (optional)
├── runs.py         # runs, metrics, persistence
├── selftest.py     # seven checks
├── suite.py        # export as an evalkit Dataset
└── cli.py
```
