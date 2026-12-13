# Project 11 — Domain-Specific Execution Sandbox

> **Build:** Executes an agent's generated code/SQL in an isolated sandbox and verifies results against an oracle instead of reading the text.
>
> **Shows:** Domain rubrics that prove business value over saturated benchmarks.

**Status:** scaffolded — specification below is the implementation contract.

## Planned module layout

```
src/exec_sandbox/
├── sandbox.py                   # Isolated execution backends: Docker (no network, read-only FS, cgroup CPU/mem/pids limits, seccomp, timeout) with a restricted subprocess fallback for local dev.
├── sql.py                       # SQL eval: seeded fixture databases, read-only connections, result-set comparison (order-insensitive, type-normalised, float tolerance).
├── python_exec.py               # Python eval: hidden unit tests + property-based tests run against generated code.
├── tasks.py                     # Domain task suites (procurement analytics SQL, data transforms).
├── grader.py                    # Execution grade: runs, passes tests, matches oracle result; captures stdout/stderr/resource usage.
├── cli.py                       # `sandbox run --suite sql`
tests/
```

Each module is listed with its responsibility; implementation lands module by
module with tests, following the platform conventions in
[`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md).

## Metrics

- Execution accuracy
- Result-set match rate
- Test pass rate
- Sandbox violation attempts (network, FS writes)

## Acceptance criteria

- [ ] Generated code cannot reach the network or host FS (escape tests)
- [ ] Hard timeouts and memory limits enforced
- [ ] Correctness judged by execution, never by reading the code

## Interfaces

- **Library:** `import exec_sandbox` — pure Python, depends only on `evalkit`.
- **CLI:** `uv run exec-sandbox --help`
- **API:** mounted by `apps/api` under `/api/v1/projects/exec-sandbox`.
- **UI:** `apps/web` route `/projects/exec-sandbox`.
