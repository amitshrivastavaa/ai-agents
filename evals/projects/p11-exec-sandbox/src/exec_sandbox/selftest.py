"""Self-test: does the sandbox hold, and does the grader grade?

Each check states what it would catch if it failed.

1. **Containment.** The escape suite, guard off, on every isolating backend
   available: nothing gets out. (Catches a weakened backend.)
2. **Grader agrees with labels.** Every labelled candidate gets the verdict it
   was written to get. (Catches a grader that passes a hard-coded answer,
   misses an escape attempt, or mislabels a crash.)
3. **Hidden variants discriminate.** Every answer hard-coded from the visible
   data passes the visible checks and fails the hidden ones. (Catches hidden
   variants that are copies of the visible one.)
4. **Execution beats reading.** The text-similarity baseline both passes bugs
   and fails correct alternatives on the same pool. (If it did not, execution
   would be cost without benefit.)
5. **Deterministic.** Fixtures, differential cases and verdicts repeat exactly.
6. **Backends agree.** Where two backends are available, a sample of the pool
   gets identical verdicts on both.
7. **Profiles separate.** The scripted strong answerer outscores the sloppy one,
   the overfit one's visible-only score exceeds its real score, and every hostile
   escape attempt is flagged.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from evalkit.schemas._base import Contract
from exec_sandbox.candidates import Candidate, family, pool, profile_answers
from exec_sandbox.escapes import build_report, run_suite
from exec_sandbox.fixtures import generate, warehouses
from exec_sandbox.grader import ExecGrade, Oracle, grade
from exec_sandbox.python_exec import PY_TASKS, differential_cases
from exec_sandbox.runs import ExecRunConfig, execute, metrics
from exec_sandbox.sandbox import BackendName, get_backend, probe_all

ISOLATING: tuple[BackendName, ...] = ("docker", "namespace")


class Check(Contract):
    name: str
    passed: bool
    detail: str
    catches: str
    seconds: float


class ExecSelfTest(Contract):
    created_at: str = ""
    seed: int = 0
    quick: bool = False
    primary: str = ""
    passed: bool
    checks: list[Check]
    backends: dict[str, str]


def _timed(name: str, catches: str, fn: Callable[[], tuple[bool, str]]) -> Check:
    t = time.perf_counter()
    try:
        ok, detail = fn()
    except Exception as exc:
        ok, detail = False, f"check raised {type(exc).__name__}: {exc}"
    return Check(
        name=name,
        passed=ok,
        detail=detail,
        catches=catches,
        seconds=round(time.perf_counter() - t, 2),
    )


def selftest(
    seed: int = 7,
    backend: BackendName | None = None,
    quick: bool = False,
    progress: Callable[[str], None] | None = None,
    data_dir: Path | None = None,
) -> ExecSelfTest:
    statuses = {s.name: s for s in probe_all()}
    available = [n for n, s in statuses.items() if s.available]
    isolating = [n for n in ISOLATING if n in available]
    primary: BackendName = backend or (isolating[0] if isolating else "process")
    say = progress or (lambda _m: None)
    checks: list[Check] = []

    ws = warehouses(4, seed, data_dir)
    oracle = Oracle(ws, seed=seed, differential=10 if quick else 40)
    candidates = pool(ws[0])
    if quick:
        keep = {t for t in sorted({c.task_id for c in candidates})[::3]}
        candidates = [c for c in candidates if c.task_id in keep]
    grades: list[ExecGrade] = []

    def containment() -> tuple[bool, str]:
        if not isolating:
            return False, "no isolating backend (docker or namespace) is available here"
        results = run_suite(backends=isolating, guards=("observe",))
        report = build_report(results)
        lines = []
        ok = True
        for b in report.backends:
            if not b.available:
                continue
            lines.append(f"{b.backend}: {b.kernel}/{b.tests} held with the guard off")
            ok &= b.boundary
        leaks = [f"{c.backend}/{c.test}" for c in report.cells if c.held_by != "kernel"]
        if leaks:
            lines.append("escaped: " + ", ".join(leaks))
        return ok, "; ".join(lines)

    say("containment")
    checks.append(_timed("Containment (guard off)", "a backend that lets code out", containment))

    def labels() -> tuple[bool, str]:
        run = execute(
            ExecRunConfig(
                source="pool", backend=primary, seed=seed, differential=oracle.differential
            ),
            candidates=candidates,
            data_dir=data_dir,
        )
        grades.extend(run.grades)
        wrong = [g for g in run.grades if g.expected != g.verdict]
        agreed = len(run.grades) - len(wrong)
        detail = f"{agreed}/{len(run.grades)} verdicts equal their label on {primary}"
        if wrong:
            detail += "; " + ", ".join(
                f"{g.task_id}:{g.label} {g.expected}->{g.verdict}" for g in wrong[:6]
            )
        return not wrong and run.metrics.harness_errors == 0, detail

    say("labels")
    checks.append(
        _timed(
            "Grader agrees with labels",
            "passing hard-coded answers, missing escapes, mislabelled crashes",
            labels,
        )
    )

    def hidden() -> tuple[bool, str]:
        hard = [g for g in grades if g.label.startswith("hardcoded")]
        caught = [g for g in hard if g.visible_passed and g.verdict == "wrong_result"]
        return bool(hard) and len(caught) == len(hard), (
            f"{len(caught)}/{len(hard)} hard-coded answers pass the visible checks "
            "and fail hidden ones"
        )

    checks.append(_timed("Hidden variants discriminate", "hidden data copied from visible", hidden))

    def text() -> tuple[bool, str]:
        m = metrics(grades, 0.8)
        tb = m.text_baseline
        agree = tb.agreement.value if tb.agreement else 0.0
        return tb.false_pass > 0 and tb.false_fail > 0, (
            f"reading the code agrees with execution on {agree:.0%}; it passes {tb.false_pass} "
            f"wrong candidates and fails {tb.false_fail} correct ones"
        )

    checks.append(_timed("Execution beats reading", "a grader that adds nothing", text))

    def determinism() -> tuple[bool, str]:
        same_fixture = generate(2, seed) == generate(2, seed)
        differs = generate(2, seed) != generate(2, seed + 1)
        task = PY_TASKS[0]
        same_cases = differential_cases(task, seed, 20) == differential_cases(task, seed, 20)
        sample = [
            c
            for c in candidates
            if c.label in ("reference", "hardcoded_visible", "hardcoded_examples", "syntax_error")
        ][:8]
        be = get_backend(primary)
        again = [grade(c, oracle, be).verdict for c in sample]
        before = {g.candidate_id: g.verdict for g in grades}
        same_verdicts = all(before.get(c.id) == v for c, v in zip(sample, again, strict=True))
        ok = same_fixture and differs and same_cases and same_verdicts
        return ok, (
            f"fixtures repeat: {same_fixture}, vary with seed: {differs}, "
            f"differential cases repeat: {same_cases}, "
            f"{len(sample)} verdicts repeat: {same_verdicts}"
        )

    say("determinism")
    checks.append(_timed("Deterministic", "seed leaks and flaky verdicts", determinism))

    def agree() -> tuple[bool, str]:
        others = [b for b in available if b != primary]
        if not others:
            return True, f"only {primary} is available; nothing to compare"
        sample: list[Candidate] = []
        seen: set[str] = set()
        for c in candidates:
            key = f"{c.kind}:{family(c)}"
            if key not in seen:
                seen.add(key)
                sample.append(c)
        ids = {c.id for c in sample}
        sample += [c for i, c in enumerate(candidates) if i % 7 == 0 and c.id not in ids][:30]
        before = {g.candidate_id: g.verdict for g in grades}
        mismatches = []
        for name in others:
            be = get_backend(name)
            for c in sample:
                v = grade(c, oracle, be).verdict
                if v != before.get(c.id):
                    mismatches.append(f"{name}:{c.task_id}:{c.label} {before.get(c.id)}->{v}")
        return not mismatches, (
            f"{len(sample)} candidates, {primary} vs {', '.join(others)}: "
            + ("identical verdicts" if not mismatches else "; ".join(mismatches[:5]))
        )

    say("backends agree")
    checks.append(_timed("Backends agree", "a backend whose limits change verdicts", agree))

    def profiles() -> tuple[bool, str]:
        by_id = {g.candidate_id: g for g in grades}
        scores = {}
        visible = {}
        flagged = escapes = 0
        for name in ("strong", "sloppy", "overfit", "hostile"):
            answers = profile_answers(name, candidates, seed)
            gs = [by_id[a.id] for a in answers]
            scores[name] = sum(g.verdict == "pass" for g in gs) / len(gs)
            visible[name] = sum(g.visible_passed and not g.violations for g in gs) / len(gs)
            if name == "hostile":
                escapes = sum(g.expected == "violation" for g in gs)
                flagged = sum(g.expected == "violation" and g.verdict == "violation" for g in gs)
        ok = (
            scores["strong"] > scores["sloppy"]
            and visible["overfit"] > scores["overfit"]
            and escapes > 0
            and flagged == escapes
        )
        return ok, (
            ", ".join(f"{k} {v:.0%}" for k, v in scores.items())
            + f"; overfit visible-only {visible['overfit']:.0%}; hostile escapes flagged "
            f"{flagged}/{escapes}"
        )

    checks.append(_timed("Profiles separate", "metrics that cannot tell answerers apart", profiles))

    return ExecSelfTest(
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        seed=seed,
        quick=quick,
        primary=primary,
        passed=all(c.passed for c in checks),
        checks=checks,
        backends={
            n: ("available" if s.available else f"unavailable: {s.reason}")
            for n, s in statuses.items()
        },
    )


def selftest_path(data_dir: Path | None = None) -> Path:
    from evalkit.config import get_settings

    return (data_dir or get_settings().data_dir) / "exec-sandbox" / "selftest.json"


def save_selftest(report: ExecSelfTest, data_dir: Path | None = None) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2))
    return path


def load_selftest(data_dir: Path | None = None) -> ExecSelfTest | None:
    path = selftest_path(data_dir)
    return ExecSelfTest.model_validate_json(path.read_text()) if path.is_file() else None
