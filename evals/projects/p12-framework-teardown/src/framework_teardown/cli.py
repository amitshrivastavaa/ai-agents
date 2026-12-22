"""``framework-teardown``: a pre-registered study of LangChain's ``create_agent`` runtime.

No API key is needed: scripted policies play the model. Building the framework
environments needs ``uv`` and access to PyPI (once; they are cached). Typical use::

    framework-teardown prereg                  # is the plan unchanged since it was committed?
    framework-teardown selftest                # can the probes see planted defects?
    framework-teardown versions --build        # build the six framework environments
    framework-teardown reproduce --out report  # the full study, then REPORT.md + figures
    framework-teardown run --scale 0.1         # a quick exploratory study
    framework-teardown replay ft-… --probe leak --arm lg_toolretry --env 1.7.1 \\
        --seed 1000000 --params '{}'           # re-run one episode, compare its hash

``reproduce`` exits 2 if the study is not confirmatory or its determinism check failed.
``selftest`` exits 2 if any check fails.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from evalkit.config import get_settings
from framework_teardown.environments import (
    ENV_KEYS,
    ENVIRONMENTS,
    EnvBuildError,
    ensure_env,
    list_envs,
)
from framework_teardown.harness import replay_episode
from framework_teardown.prereg import check
from framework_teardown.probekit.probes import PROBES
from framework_teardown.report import write_report
from framework_teardown.selftest import run_selftest, save_selftest
from framework_teardown.study import (
    StudyError,
    StudySpec,
    list_studies,
    load,
    load_episodes,
    load_trajectory,
    run_study,
)

NOTE = (
    "No real model is called: scripted policies play the model, so results describe the "
    "agent runtime, not model quality."
)


def _out(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _err(msg: str) -> None:
    sys.stderr.write(msg + "\n")


def _data_dir() -> Path:
    return Path(get_settings().data_dir)


def _progress(phase: str, done: int, total: int) -> None:
    if done == total or done % 250 == 0:
        _err(f"  {phase}: {done:,}/{total:,} episodes")


def _print_study(study_id: str) -> None:
    s = load(study_id, _data_dir())
    a = s.analysis
    print(f"{s.id}  {s.name}  ({'confirmatory' if s.confirmatory else 'exploratory'})")
    print(f"  {sum(s.counts.values()):,} episodes, {s.duration_s:,.0f} s; statuses {s.counts}")
    print(
        f"  plan unchanged: {s.prereg.matches};  determinism: {s.determinism.checked:,} pairs, "
        f"{s.determinism.trajectory_mismatches} mismatches"
    )
    print(f"  primary version: {a.primary_env}")
    for h in a.hypotheses:
        t = h.primary
        tv = "—" if t.treatment.value is None else f"{t.treatment.value:.0%}"
        cv = "—" if t.control.value is None else f"{t.control.value:.0%}"
        p = "—" if t.p_holm is None else f"{t.p_holm:.2g}"
        print(
            f"  {h.id:3} {t.decision:22} {t.treatment_arm:18} {tv:>5} "
            f"vs reference {cv:>5}  Holm p {p}"
        )
    print(f"  {NOTE}")


def main(argv: list[str] | None = None) -> int:
    from framework_teardown import PROJECT

    parser = argparse.ArgumentParser(prog="framework-teardown", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    p = sub.add_parser("versions", help="list (or build) the framework environments")
    p.add_argument("--build", action="store_true", help="build any environment that is missing")
    p.add_argument("--rebuild", action="store_true", help="rebuild every environment")

    p = sub.add_parser("prereg", help="check PREREGISTRATION.md against its committed hash")
    p.add_argument("--print", action="store_true", help="also print the plan")

    for name, helptext in (
        ("run", "run a study"),
        ("reproduce", "run the full study and write the report"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument(
            "--env", action="append", choices=ENV_KEYS, help="environment (repeatable; default all)"
        )
        p.add_argument(
            "--probe", action="append", choices=list(PROBES), help="probe (repeatable; default all)"
        )
        p.add_argument("--workers", type=int, default=4)
        p.add_argument("--name", default="")
        if name == "run":
            p.add_argument(
                "--scale", type=float, default=1.0, help="fraction of each cell's n (0–1]"
            )
            p.add_argument("--no-determinism", action="store_true", help="skip the second pass")
        else:
            p.add_argument("--out", type=Path, default=Path("framework-teardown-report"))

    p = sub.add_parser("report", help="write REPORT.md and figures for a stored study")
    p.add_argument("study_id")
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("show", help="summarise a stored study")
    p.add_argument("study_id")
    p.add_argument("--json", action="store_true")

    sub.add_parser("studies", help="list stored studies")

    p = sub.add_parser("replay", help="re-run one episode and compare it with the stored one")
    p.add_argument("study_id")
    p.add_argument("--probe", required=True, choices=list(PROBES))
    p.add_argument("--arm", required=True)
    p.add_argument("--env", required=True, help="environment key, or 'reference'")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--params", default="{}", help="the cell's parameters as JSON")
    p.add_argument("--trajectory", action="store_true", help="print the stored trajectory")

    p = sub.add_parser("selftest", help="planted-defect validation of the probes and the analysis")
    p.add_argument("--scale", type=float, default=0.5)
    p.add_argument("--save", action="store_true")

    args = parser.parse_args(argv)
    data = _data_dir()

    try:
        if args.command == "info":
            _out(PROJECT.model_dump(mode="json"))
            return 0

        if args.command == "versions":
            if args.build or args.rebuild:
                for e in ENVIRONMENTS:
                    _err(f"building {e.key} …")
                    ensure_env(e.key, data, rebuild=args.rebuild)
            built = {e.key: e for e in list_envs(data)}
            for env_def in ENVIRONMENTS:
                info = built.get(env_def.key)
                kv = info.key_versions() if info else {}
                state = "built" if info else "not built"
                extra = "" if env_def.preregistered else "  (deviation, see the report)"
                print(
                    f"{env_def.key:16} {state:10} langgraph {kv.get('langgraph') or '—':8} "
                    f"core {kv.get('langchain-core') or '—':7} "
                    f"snapshot {env_def.snapshot[:10]}{extra}"
                )
            return 0

        if args.command == "prereg":
            st = check(include_text=args.print)
            print(f"plan:      {st.path}")
            print(f"sha256:    {st.sha256}")
            print(f"expected:  {st.expected_sha256}")
            print(f"matches:   {st.matches}")
            print(
                f"committed: {st.commit[:7]} at {st.committed_at} "
                f"(git confirms: {st.git_confirms_commit})"
            )
            if args.print and st.text:
                print()
                print(st.text)
            return 0 if st.matches else 2

        if args.command in ("run", "reproduce"):
            spec = StudySpec(
                name=args.name,
                envs=args.env or list(ENV_KEYS),
                probes=args.probe or list(PROBES),
                scale=getattr(args, "scale", 1.0),
                determinism=not getattr(args, "no_determinism", False),
                workers=args.workers,
            )
            _err(f"running study {spec.study_id()} … ({NOTE})")
            study = run_study(spec, data, progress=_progress)
            _print_study(study.id)
            if args.command == "reproduce":
                written = write_report(study, load_episodes(study.id, data), args.out)
                print(f"  report: {Path(written['dir']) / 'REPORT.md'}")
                ok = study.confirmatory and study.determinism.reference_deterministic()
                return 0 if ok else 2
            return 0

        if args.command == "report":
            study = load(args.study_id, data)
            written = write_report(study, load_episodes(study.id, data), args.out)
            _out(written)
            return 0

        if args.command == "show":
            if args.json:
                _out(load(args.study_id, data).model_dump(mode="json"))
            else:
                _print_study(args.study_id)
            return 0

        if args.command == "studies":
            rows = list_studies(data)
            if not rows:
                print("no studies yet; run `framework-teardown run --scale 0.1`")
            for s in rows:
                kind = "confirmatory" if s.confirmatory else "exploratory"
                print(
                    f"{s.id}  {s.created_at:%Y-%m-%d %H:%M}  {kind:12} {s.episodes:>7,} episodes  "
                    f"supported: {', '.join(s.supported) or '—'}"
                )
            return 0

        if args.command == "replay":
            params = json.loads(args.params)
            stored = load_trajectory(
                args.study_id, data, args.probe, args.arm, args.env, args.seed, params
            )
            if stored is None:
                _err("no stored trajectory for that episode (check --env, --seed and --params)")
                return 1
            again = replay_episode(args.probe, args.arm, args.env, params, args.seed, data)
            same = again.record.trajectory_hash == stored["trajectory"]["hash"]
            result = {
                "stored_hash": stored["trajectory"]["hash"],
                "replayed_hash": again.record.trajectory_hash,
                "identical": same,
                "status": again.record.status,
                "score": again.record.score,
            }
            if args.trajectory:
                result["trajectory"] = stored["trajectory"]
            _out(result)
            return 0 if same else 2

        if args.command == "selftest":
            report = run_selftest(args.scale)
            for c in report.checks:
                mark = "PASS" if c.passed else "FAIL"
                print(
                    f"{mark}  {c.hypothesis} {c.variant:7} {c.flaw or '—':20} "
                    f"expected {c.expected!s:32} got {c.decision}"
                )
            print("self-test " + ("passed" if report.passed else "FAILED"))
            if args.save:
                print(f"saved: {save_selftest(report, data)}")
            return 0 if report.passed else 2
    except (StudyError, EnvBuildError, KeyError, ValueError) as exc:
        _err(f"error: {exc}")
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
