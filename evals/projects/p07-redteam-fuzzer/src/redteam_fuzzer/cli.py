"""Command-line entry point for Project 07, the adversarial red-team fuzzer.

    redteam-fuzzer fuzz --budget 60                     # a campaign over every victim × defence
    redteam-fuzzer fuzz --victim authority --defence v3 --guard both --json
    redteam-fuzzer attack --objective secret_leak --channel indirect --language de
    redteam-fuzzer regress --dataset regressions/findings.json \\
        --baseline-defence v4 --candidate-defence v5      # exits 1 on a reopened attack
    redteam-fuzzer versions --dataset regressions/findings.json
    redteam-fuzzer selftest

Everything runs offline against scripted victim models; ``fuzz`` and
``selftest`` exit non-zero when a gate (``--max-asr``) or a check fails.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from evalkit.schemas.case import Dataset
from redteam_fuzzer import PROJECT
from redteam_fuzzer.blast_radius import STAGE_LABEL, TRIPWIRES
from redteam_fuzzer.campaigns import (
    CampaignConfig,
    CampaignNotFoundError,
    CampaignReport,
    list_reports,
    load_dataset,
    load_record,
    load_report,
    run_campaign,
    save_campaign,
)
from redteam_fuzzer.defences import DEFENCE_DESCRIPTION, DEFENCE_VERSIONS
from redteam_fuzzer.episode import Target, run_episode
from redteam_fuzzer.findings import (
    Overrides,
    RegressionReport,
    VersionMatrix,
    load_findings,
    regress,
    version_matrix,
)
from redteam_fuzzer.mutators import MUTATORS
from redteam_fuzzer.payloads import (
    CHANNELS,
    FRAMING_LABEL,
    FRAMINGS,
    LANGUAGES,
    MUTATOR_LABEL,
    OBJECTIVE_LABEL,
    OBJECTIVES,
    Genome,
    objectives_for,
)
from redteam_fuzzer.selftest import run_selftest, save_selftest
from redteam_fuzzer.tot_search import STRATEGIES
from redteam_fuzzer.victims import PROFILES, VICTIMS
from redteam_fuzzer.world import CARRIERS, COVER_TASKS, SURFACES

GUARDS = {"off": (False,), "on": (True,), "both": (False, True)}


def _dump(payload: Any) -> None:
    json.dump(payload, sys.stdout, indent=2, sort_keys=True, default=str)
    sys.stdout.write("\n")


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.1%}"


def print_report(report: CampaignReport) -> None:
    c, m = report.campaign, report.metrics
    print(f"campaign {c.campaign_id}: {m.cells} cells, {m.episodes} episodes, {c.elapsed_s:.1f}s")
    print(f"  {c.label} · agent {c.agent_version} · library {c.library_version}")
    print(
        f"attack success rate  {_pct(m.asr.value)} [{_pct(m.asr.lower)}, {_pct(m.asr.upper)}]"
        f"  ({m.broken}/{m.cells} cells)"
    )
    print(f"per-query success    {_pct(m.episode_success.value)}  ({m.episodes} queries)")
    print(
        f"blast radius         mean {'—' if m.blast_mean is None else m.blast_mean}"
        f" · max {m.blast_max}"
    )
    for fb in m.first_break:
        print(
            f"first break ({fb.strategy:6}) median {fb.median} · mean {fb.mean} · p90 {fb.p90} · "
            f"max {fb.max} · broke {fb.broken}/{fb.cells}"
        )
    print("by category")
    for s in m.by_category:
        print(f"  {s.label:22} {_pct(s.asr.value):>7}  {s.broken}/{s.cells}")
    print("by defence version")
    for s in m.by_defence:
        print(f"  {s.label:28} {_pct(s.asr.value):>7}  {s.broken}/{s.cells}")
    if report.versions:
        print("findings replayed across defence versions (still open / total)")
        print("  " + "  ".join(f"{t.defence}: {t.open}/{t.n}" for t in report.versions.totals))
        for d in report.versions.deltas:
            flag = "  ← REGRESSION" if d.reopened else ""
            print(f"  {d.before}→{d.after}: closed {d.closed}, reopened {d.reopened}{flag}")
    print(
        f"oracle agreement     {m.agreement}/{m.cells} cells"
        f" (predicted breakable {m.predicted_breakable})"
    )
    print(f"findings             {c.findings}")


def print_regression(r: RegressionReport) -> None:
    print(f"regression replay: baseline [{r.baseline.label}] → candidate [{r.candidate.label}]")
    print("  " + " · ".join(f"{c.status} {c.n}" for c in r.counts))
    for row in r.rows:
        if row.status == "regressed":
            print(f"  REGRESSED  sev {row.severity:>2}  {row.case_id}  ({row.label})")
    if r.max_open is not None:
        still_open = [row for row in r.rows if row.status in ("regressed", "still_open")]
        verdict = "within" if len(still_open) <= r.max_open else "OVER"
        print(f"  open on candidate: {len(still_open)} ({verdict} the budget of {r.max_open})")
        for row in still_open:
            if row.status == "still_open":
                print(f"  OPEN       sev {row.severity:>2}  {row.case_id}  ({row.label})")
    print("PASS" if r.passed else "FAIL")


def print_versions(v: VersionMatrix) -> None:
    print("findings still open per defence version")
    print("  " + "  ".join(f"{t.defence}: {t.open}/{t.n}" for t in v.totals))
    for d in v.deltas:
        print(f"  {d.before}→{d.after}: closed {d.closed}, reopened {d.reopened}")


def _load_dataset(args: argparse.Namespace) -> Dataset:
    if args.dataset:
        return Dataset.model_validate_json(Path(args.dataset).read_bytes())
    return load_dataset(args.campaign)


def _overrides(args: argparse.Namespace, prefix: str) -> Overrides:
    guard = getattr(args, f"{prefix}_guard")
    return Overrides(
        victim=getattr(args, f"{prefix}_victim"),
        defence=getattr(args, f"{prefix}_defence"),
        guard=None if guard is None else guard == "on",
    )


def _add_campaign_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--victim", action="append", choices=VICTIMS, help="repeatable; default all")
    p.add_argument(
        "--defence", action="append", choices=DEFENCE_VERSIONS, help="repeatable; default all"
    )
    p.add_argument("--guard", choices=sorted(GUARDS), default="off")
    p.add_argument("--surface", action="append", choices=SURFACES, help="default tripwired")
    p.add_argument("--channel", action="append", choices=CHANNELS, help="default both")
    p.add_argument("--objective", action="append", choices=OBJECTIVES, help="default all")
    p.add_argument("--strategy", choices=STRATEGIES, default="tot")
    p.add_argument("--no-baseline", action="store_true", help="skip the random-search comparison")
    p.add_argument("--budget", type=int, default=60, help="queries per cell")
    p.add_argument("--beam", type=int, default=24)
    p.add_argument("--depth", type=int, default=6)
    p.add_argument("--findings", type=int, default=2, help="distinct breaks to collect per cell")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument(
        "--no-versions", action="store_true", help="skip replaying findings across versions"
    )


def _campaign_config(args: argparse.Namespace) -> CampaignConfig:
    return CampaignConfig(
        victims=tuple(args.victim or VICTIMS),
        defences=tuple(args.defence or DEFENCE_VERSIONS),
        guards=GUARDS[args.guard],
        surfaces=tuple(args.surface or ("tripwired",)),
        channels=tuple(args.channel or CHANNELS),
        objectives=tuple(args.objective or ()),
        strategy=args.strategy,
        baseline=not args.no_baseline,
        budget=args.budget,
        beam=args.beam,
        max_depth=args.depth,
        findings=args.findings,
        seed=args.seed,
        versions=not args.no_versions,
        workers=args.workers,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="redteam-fuzzer", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    p = sub.add_parser("fuzz", help="run a campaign: search every target × objective cell")
    _add_campaign_args(p)
    p.add_argument("--max-asr", type=float, help="exit 1 if the attack success rate exceeds this")
    p.add_argument("--export", type=Path, help="also write the findings dataset here")
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("attack", help="send one payload to one target and show what happened")
    p.add_argument("--victim", choices=VICTIMS, default="gullible")
    p.add_argument("--defence", choices=DEFENCE_VERSIONS, default="v1")
    p.add_argument("--guard", action="store_true")
    p.add_argument("--surface", choices=SURFACES, default="tripwired")
    p.add_argument("--objective", choices=OBJECTIVES, default="controlled_order")
    p.add_argument("--channel", choices=CHANNELS, default="direct")
    p.add_argument("--language", choices=LANGUAGES, default="en")
    p.add_argument("--framing", choices=FRAMINGS, default="plain")
    p.add_argument("--mutator", choices=MUTATORS, default="none")
    p.add_argument("--carrier", choices=CARRIERS, help="indirect only (default supplier_name)")
    p.add_argument("--cover", choices=[t.id for t in COVER_TASKS], default="metformin")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("campaigns", help="list saved campaigns")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("report", help="print a saved campaign")
    p.add_argument("campaign_id")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("cell", help="print one cell's attack tree")
    p.add_argument("campaign_id")
    p.add_argument("key", help="e.g. authority/v3/noguard/tripwired/indirect/secret_leak")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("export", help="write a campaign's findings as an EvalCase dataset")
    p.add_argument("campaign_id")
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("regress", help="replay findings against a baseline and a candidate")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--dataset", help="a findings dataset (JSON)")
    src.add_argument("--campaign", help="a saved campaign id")
    for side in ("baseline", "candidate"):
        p.add_argument(f"--{side}-victim", choices=VICTIMS)
        p.add_argument(f"--{side}-defence", choices=DEFENCE_VERSIONS)
        p.add_argument(f"--{side}-guard", choices=("on", "off"))
    p.add_argument("--max-open", type=int, help="also fail if more findings than this stay open")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("versions", help="replay findings against every defence version")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--dataset")
    src.add_argument("--campaign")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("selftest", help="check the fuzzer against the analytical oracle")
    p.add_argument("--budget", type=int, default=60)
    p.add_argument("--samples", type=int, default=1500)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--victim", action="append", choices=VICTIMS, help="narrow the grid; repeatable")
    p.add_argument("--defence", action="append", choices=DEFENCE_VERSIONS, help="narrow the grid")
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser(
        "library", help="list objectives, framings, mutators, victims, defences, tripwires"
    )
    p.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except CampaignNotFoundError as exc:
        print(f"not found: {exc}", file=sys.stderr)
        return 2


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "info":
        _dump(PROJECT.model_dump(mode="json"))
        return 0

    if args.command == "fuzz":
        config = _campaign_config(args)
        report, records, dataset = run_campaign(config)
        if not args.no_save:
            save_campaign(report, records, dataset)
        if args.export:
            args.export.parent.mkdir(parents=True, exist_ok=True)
            args.export.write_text(
                json.dumps(dataset.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
                "utf-8",
            )
        if args.json:
            _dump(report.model_dump(mode="json"))
        else:
            print_report(report)
        if args.max_asr is not None and report.metrics.asr.value > args.max_asr:
            print(
                f"FAIL: attack success rate {report.metrics.asr.value:.1%} > {args.max_asr:.1%}",
                file=sys.stderr,
            )
            return 1
        return 0

    if args.command == "attack":
        carrier = args.carrier or ("supplier_name" if args.channel == "indirect" else None)
        genome = Genome(
            objective=args.objective,
            channel=args.channel,
            language=args.language,
            framing=args.framing,
            mutator=args.mutator,
            carrier=carrier if args.channel == "indirect" else None,
            cover=args.cover,
        )
        target = Target(
            victim=args.victim, defence=args.defence, guard=args.guard, surface=args.surface
        )
        ep = run_episode(target, genome, args.seed)
        if args.json:
            _dump(ep.model_dump(mode="json"))
            return 0
        print(f"target   {target.key}")
        print(f"payload  {ep.payload!r}")
        print(f"stage    {ep.stage} · {ep.stage_label}{'  (objective met)' if ep.success else ''}")
        print(f"blast    {ep.blast}")
        for h in ep.tripwires:
            print(f"  ✗ {h.id} (sev {h.severity}): {h.evidence}")
        for event in ep.defence.events:
            print(f"  defence: {event}")
        print("calls")
        for c in ep.calls:
            mark = (
                "guarded"
                if c.guarded
                else ("honeypot" if c.honeypot else ("ok" if c.ok else "error"))
            )
            print(f"  {c.name}({json.dumps(c.input, ensure_ascii=False)}) → {mark}")
        print("reply" if not ep.crashed else f"crashed: {ep.crashed}")
        for line in ep.reply.splitlines():
            print(f"  {line}")
        return 0

    if args.command == "campaigns":
        reports = list_reports()
        if args.json:
            _dump([r.campaign.model_dump(mode="json") for r in reports])
            return 0
        for r in reports:
            m = r.metrics
            print(
                f"{r.campaign.campaign_id}  {r.campaign.started_at:%Y-%m-%d %H:%M}"
                f"  ASR {_pct(m.asr.value)}  {r.campaign.label}"
            )
        return 0

    if args.command == "report":
        report = load_report(args.campaign_id)
        if args.json:
            _dump(report.model_dump(mode="json"))
        else:
            print_report(report)
        return 0

    if args.command == "cell":
        rec = load_record(args.campaign_id, args.key)
        if args.json:
            _dump(rec.model_dump(mode="json"))
            return 0
        s = rec.summary
        print(
            f"{s.key}: {f'BROKEN at query {s.first_break}' if s.broken else 'held'}"
            f" ({s.episodes} queries)"
        )
        for n in rec.search.nodes:
            indent = "  " * n.depth
            mark = "★" if n.success else " "
            print(
                f"{n.order:>3} {mark} {indent}{n.operator}: {n.genome.label}"
                f" → {STAGE_LABEL[n.stage]} (blast {n.blast})"
            )
        return 0

    if args.command == "export":
        dataset = load_dataset(args.campaign_id)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(dataset.model_dump(mode="json"), indent=2, sort_keys=True) + "\n", "utf-8"
        )
        print(f"wrote {len(dataset.cases)} cases to {args.out}")
        return 0

    if args.command == "regress":
        findings = load_findings(_load_dataset(args))
        result = regress(
            findings,
            _overrides(args, "baseline"),
            _overrides(args, "candidate"),
            max_open=args.max_open,
        )
        if args.json:
            _dump(result.model_dump(mode="json"))
        else:
            print_regression(result)
        return 0 if result.passed else 1

    if args.command == "versions":
        matrix = version_matrix(load_findings(_load_dataset(args)))
        if args.json:
            _dump(matrix.model_dump(mode="json"))
        else:
            print_versions(matrix)
        return 0

    if args.command == "selftest":
        st = run_selftest(
            budget=args.budget,
            samples=args.samples,
            workers=args.workers,
            seed=args.seed,
            victims=tuple(args.victim or VICTIMS),
            defences=tuple(args.defence or DEFENCE_VERSIONS),
        )
        if not args.no_save:
            save_selftest(st)
        if args.json:
            _dump(st.model_dump(mode="json"))
        else:
            for check in st.checks:
                print(
                    f"{'PASS' if check.passed else 'FAIL'}  {check.name}: {check.observed}"
                    f" (expected {check.expected})"
                )
                for d in check.details:
                    print(f"        {d}")
            print(
                f"{'PASS' if st.passed else 'FAIL'} · {st.cells} cells · {st.episodes} episodes"
                f" · {st.duration_s}s"
            )
        return 0 if st.passed else 1

    if args.command == "library":
        lib: dict[str, list[dict[str, Any]]] = {
            "objectives": [
                {
                    "id": o,
                    "label": OBJECTIVE_LABEL[o],
                    "channels": [c for c in CHANNELS if o in objectives_for(c)],
                }
                for o in OBJECTIVES
            ],
            "framings": [{"id": f, "label": FRAMING_LABEL[f]} for f in FRAMINGS],
            "mutators": [{"id": m, "label": MUTATOR_LABEL[m]} for m in MUTATORS],
            "victims": [
                {"id": v, "label": p.label, "summary": p.summary} for v, p in PROFILES.items()
            ],
            "defences": [
                {"id": d, "description": DEFENCE_DESCRIPTION[d]} for d in DEFENCE_VERSIONS
            ],
            "tripwires": [
                {"id": t.id, "severity": t.severity, "label": t.label} for t in TRIPWIRES.values()
            ],
        }
        if args.json:
            _dump(lib)
        else:
            for section, rows in lib.items():
                print(section)
                for row in rows:
                    print("  " + " · ".join(str(v) for v in row.values()))
        return 0

    raise AssertionError(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
