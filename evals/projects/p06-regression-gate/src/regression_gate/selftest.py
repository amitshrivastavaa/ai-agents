"""Validate the gate end to end against labelled source mutations.

For every :data:`~regression_gate.mutations.MUTATIONS` entry the self-test

1. copies the agents checkout (``agents/`` and ``lib/``) to a scratch directory;
2. applies the mutation's edits to that copy;
3. runs ``regression-gate check`` in a *subprocess* whose agents root is the
   copy (``EVALKIT_AGENTS_ROOT``), exactly as CI runs it on a pull request;
4. compares the decision, the blocking rules and the reported drift kinds
   with the mutation's expectation.

Running in a subprocess matters: the agent modules are imported fresh from
the mutated copy, so nothing from the parent process's imports can leak in.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from evalkit.config import get_settings
from evalkit.schemas import Contract
from evalkit.sut.repo_agents import agents_root
from regression_gate.cassette import DivergenceKind
from regression_gate.gate import EXIT_BLOCK, EXIT_PASS, Decision, GateReport
from regression_gate.golden import load_golden
from regression_gate.mutations import MUTATIONS, Mutation

SELFTEST_FILE = "selftest.json"


class MutationResult(Contract):
    mutation_id: str
    title: str
    change: str
    effect: str
    expected: Decision
    expected_rules: tuple[str, ...]
    expected_drift: tuple[str, ...]
    actual: Decision | None
    actual_rules: tuple[str, ...] = ()
    actual_drift: tuple[str, ...] = ()
    exit_code: int
    check_id: str | None = None
    headline: str | None = None
    tool_call_delta: float | None = None
    pass_rate_delta: float | None = None
    regressed: int = 0
    duration_s: float
    ok: bool
    problems: tuple[str, ...] = ()


class GateSelfTest(Contract):
    created_at: datetime
    golden_fingerprint: str | None
    passed: bool
    results: tuple[MutationResult, ...]

    @property
    def n_ok(self) -> int:
        return sum(r.ok for r in self.results)


def _copy_checkout(source: Path, target: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")
    for name in ("agents", "lib"):
        shutil.copytree(source / name, target / name, ignore=ignore)


def _drift_kinds(report: GateReport) -> tuple[str, ...]:
    return tuple(sorted(d.kind for d in report.comparison.drift if d.kind != "ended_early"))


def _judge(m: Mutation, report: GateReport | None, exit_code: int) -> list[str]:
    if report is None:
        return [f"the gate did not produce a report (exit {exit_code})"]
    problems = []
    if report.decision is not m.expected:
        problems.append(f"decision {report.decision.value}, expected {m.expected.value}")
    expected_exit = EXIT_BLOCK if m.expected is Decision.BLOCK else EXIT_PASS
    if exit_code != expected_exit:
        problems.append(f"exit code {exit_code}, expected {expected_exit}")
    if set(report.blocking_rules) != set(m.expected_rules):
        problems.append(
            f"blocking rules {sorted(report.blocking_rules)}, expected {sorted(m.expected_rules)}"
        )
    warnings = {r.rule for r in report.reasons if r.level == "warn"}
    missing = set(m.expected_warnings) - warnings
    if missing:
        problems.append(f"missing warnings {sorted(missing)}")
    drift: set[DivergenceKind] = {d.kind for d in report.comparison.drift} - {"ended_early"}
    if drift != set(m.expected_drift):
        problems.append(f"drift {sorted(drift)}, expected {sorted(m.expected_drift)}")
    return problems


async def run_mutation(
    m: Mutation,
    *,
    source_root: Path | None = None,
    data_dir: Path | None = None,
    golden_dir: Path | None = None,
    save: bool = True,
) -> MutationResult:
    source_root = source_root or agents_root()
    data_dir = (data_dir or get_settings().data_dir).resolve()
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix=f"gate-{m.id}-") as tmp:
        root = Path(tmp) / "checkout"
        _copy_checkout(source_root, root)
        m.apply(root)
        out = Path(tmp) / "report.json"
        cmd = [sys.executable, "-m", "regression_gate.cli"]
        if golden_dir is not None:
            cmd += ["--golden", str(golden_dir.resolve())]
        cmd += [
            "check",
            "--label",
            f"selftest:{m.id}",
            "--json",
            str(out),
            "--quiet",
        ]
        if not save:
            cmd.append("--no-save")
        env = {
            **os.environ,
            "EVALKIT_AGENTS_ROOT": str(root),
            "EVALKIT_DATA_DIR": str(data_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        env.pop("GITHUB_STEP_SUMMARY", None)
        env.pop("GITHUB_OUTPUT", None)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=root,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        exit_code = proc.returncode if proc.returncode is not None else -1
        report = GateReport.model_validate_json(out.read_bytes()) if out.is_file() else None
    problems = _judge(m, report, exit_code)
    if report is None and stderr:
        problems.append(stderr.decode(errors="replace").strip().splitlines()[-1][:300])
    tool = report.comparison.metric("tool_call_accuracy") if report else None
    pass_rate = report.comparison.metric("pass_rate") if report else None
    return MutationResult(
        mutation_id=m.id,
        title=m.title,
        change=m.change,
        effect=m.effect,
        expected=m.expected,
        expected_rules=tuple(sorted(m.expected_rules)),
        expected_drift=tuple(sorted(m.expected_drift)),
        actual=report.decision if report else None,
        actual_rules=tuple(sorted(report.blocking_rules)) if report else (),
        actual_drift=_drift_kinds(report) if report else (),
        exit_code=exit_code,
        check_id=report.check_id if report else None,
        headline=report.headline if report else None,
        tool_call_delta=tool.delta if tool else None,
        pass_rate_delta=pass_rate.delta if pass_rate else None,
        regressed=sum(1 for c in report.comparison.changes if c.kind == "regressed")
        if report
        else 0,
        duration_s=round(time.perf_counter() - started, 2),
        ok=not problems,
        problems=tuple(problems),
    )


async def run_selftest(
    mutations: Sequence[Mutation] = MUTATIONS,
    *,
    concurrency: int = 4,
    data_dir: Path | None = None,
    golden_dir: Path | None = None,
    save: bool = True,
) -> GateSelfTest:
    semaphore = asyncio.Semaphore(concurrency)

    async def one(m: Mutation) -> MutationResult:
        async with semaphore:
            return await run_mutation(m, data_dir=data_dir, golden_dir=golden_dir, save=save)

    results = await asyncio.gather(*(one(m) for m in mutations))
    try:
        fingerprint: str | None = load_golden(golden_dir).manifest.fingerprint
    except (FileNotFoundError, RuntimeError):
        fingerprint = None
    return GateSelfTest(
        created_at=datetime.now(UTC).replace(microsecond=0),
        golden_fingerprint=fingerprint,
        passed=all(r.ok for r in results),
        results=tuple(results),
    )


def selftest_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "regression-gate" / SELFTEST_FILE


def save_selftest(report: GateSelfTest, data_dir: Path | None = None) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def load_selftest(data_dir: Path | None = None) -> GateSelfTest | None:
    path = selftest_path(data_dir)
    if not path.is_file():
        return None
    return GateSelfTest.model_validate_json(path.read_bytes())
