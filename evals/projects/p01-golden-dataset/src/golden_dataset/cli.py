"""``golden-dataset`` — build, audit, baseline and maintain golden datasets.

Exit codes: 0 success, 1 a check failed (audit, reproduce, PII bench), 2 usage
or input error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from evalkit.config import Settings, get_settings
from evalkit.logging import configure_logging
from evalkit.schemas import Split
from evalkit.storage import RunStore, create_db_engine
from golden_dataset import PROJECT
from golden_dataset.audit import audit
from golden_dataset.baseline import (
    AgentSpecError,
    diff_baselines,
    find_baseline,
    run_baseline,
    save_baseline,
)
from golden_dataset.builder import BuildError, build, serialize_cases, serialize_manifest, write
from golden_dataset.config import BuildConfig
from golden_dataset.repository import (
    PACKAGED_ROOT,
    DatasetNotFoundError,
    DatasetRepository,
    IntegrityError,
)

DEFAULT_DATASET = "procurement-golden"


def _signing_key(settings: Settings) -> bytes | None:
    return settings.signing_key.get_secret_value().encode() if settings.signing_key else None


def _repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return Path(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return Path.cwd()


def _split_ref(ref: str) -> tuple[str, str | None]:
    name, _, version = ref.partition("@")
    return name, version or None


def _emit(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, sort_keys=True, default=str)
    sys.stdout.write("\n")


def _repo(settings: Settings) -> DatasetRepository:
    return DatasetRepository(settings.data_dir, signing_key=_signing_key(settings))


# ── commands ──────────────────────────────────────────────────────────────


def cmd_build(args: argparse.Namespace, settings: Settings) -> int:
    overrides: dict[str, Any] = {}
    if args.config:
        overrides.update(json.loads(Path(args.config).read_text()))
    for field in ("seed", "size", "version", "name"):
        if getattr(args, field) is not None:
            overrides[field] = getattr(args, field)
    config = BuildConfig.model_validate(overrides)
    result = build(config, repo_root=_repo_root(args.repo_root), signing_key=_signing_key(settings))
    report = audit(result.dataset, result.manifest)
    if args.release:
        out = PACKAGED_ROOT / config.name / config.version
    elif args.out:
        out = Path(args.out)
    else:
        out = settings.data_dir / "datasets" / config.name / config.version
    if not report.passed:
        _print_audit(report.model_dump(mode="json"))
        print("build failed audit; nothing written", file=sys.stderr)
        return 1
    write(result, out)
    m = result.manifest
    print(f"built {m.name}@{m.version}: {m.counts.total} cases, fingerprint {m.fingerprint}")
    print(f"  splits      {m.counts.by_split}")
    print(f"  dropped     {m.contamination.dropped} of {m.contamination.candidates} candidates")
    print(
        f"  PII         {sum(m.pii.detected.values())} spans scrubbed in "
        f"{m.pii.cases_with_pii} cases; residual {sum(m.pii.residual.values())}"
    )
    print(f"  signed      {'yes' if m.signature else 'no (set EVALKIT_SIGNING_KEY)'}")
    print(f"  written to  {out}")
    return 0


def cmd_reproduce(args: argparse.Namespace, settings: Settings) -> int:
    """Rebuild from a manifest's recorded config and compare bytes."""
    name, version = _split_ref(args.dataset)
    loaded = _repo(settings).load(name, version)
    if loaded.manifest.lineage:
        print(
            "dataset has ingests in its lineage; only pure builds are reproducible", file=sys.stderr
        )
        return 2
    result = build(loaded.manifest.config, repo_root=_repo_root(args.repo_root))
    same_cases = (
        serialize_cases(result.dataset.cases) == (loaded.ref.path / "cases.jsonl").read_bytes()
    )
    rebuilt = result.manifest.model_copy(update={"signature": loaded.manifest.signature})
    same_manifest = serialize_manifest(rebuilt) == (loaded.ref.path / "manifest.json").read_bytes()
    print(f"cases.jsonl   {'identical' if same_cases else 'DIFFERS'}")
    print(f"manifest.json {'identical' if same_manifest else 'DIFFERS'}")
    return 0 if same_cases and same_manifest else 1


def _print_audit(report: dict[str, Any]) -> None:
    for c in report["checks"]:
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"  [{mark}] {c['name']:<22} {c['detail']}")
        for f in c["failures"][:10]:
            print(f"           - {f}")


def cmd_audit(args: argparse.Namespace, settings: Settings) -> int:
    name, version = _split_ref(args.dataset)
    loaded = _repo(settings).load(name, version)
    report = audit(loaded.dataset, loaded.manifest).model_dump(mode="json")
    report["signature_verified"] = loaded.signature_verified
    if args.json:
        _emit(report)
    else:
        print(f"audit {loaded.manifest.name}@{loaded.manifest.version} ({loaded.ref.path})")
        _print_audit(report)
        sig = {True: "verified", False: "INVALID", None: "not checked (no key or unsigned)"}
        print(f"  signature: {sig[loaded.signature_verified]}")
        print("PASSED" if report["passed"] else "FAILED")
    return 0 if report["passed"] else 1


def cmd_list(args: argparse.Namespace, settings: Settings) -> int:
    refs = _repo(settings).list()
    if args.json:
        _emit(
            [
                {"name": r.name, "version": r.version, "path": str(r.path), "packaged": r.packaged}
                for r in refs
            ]
        )
        return 0
    for r in refs:
        print(f"{r.name}@{r.version}  {'packaged' if r.packaged else 'local':<8}  {r.path}")
    return 0


def cmd_show(args: argparse.Namespace, settings: Settings) -> int:
    name, version = _split_ref(args.dataset)
    m = _repo(settings).load(name, version).manifest
    _emit(m.model_dump(mode="json", exclude={"contamination": {"references"}}))
    return 0


def cmd_baseline(args: argparse.Namespace, settings: Settings) -> int:
    name, version = _split_ref(args.dataset)
    loaded = _repo(settings).load(name, version)
    split = None if args.split == "all" else Split(args.split)
    store = None if args.no_store else RunStore(create_db_engine(settings.resolved_database_url))
    seed = args.seed if args.seed is not None else settings.global_seed
    baseline = asyncio.run(
        run_baseline(
            loaded,
            args.agent,
            split=split,
            seed=seed,
            concurrency=args.concurrency,
            timeout_s=args.timeout,
            store=store,
        )
    )
    path = save_baseline(baseline, settings.data_dir)
    s = baseline.run.summary
    assert s is not None
    if args.json:
        _emit(baseline.model_dump(mode="json", exclude={"outcomes"}))
        return 0
    pr = s.pass_rate
    print(
        f"baseline {baseline.run_id}  {args.agent} on {name}@{loaded.manifest.version} "
        f"[{args.split}]"
    )
    print(
        f"  pass rate  {pr.value:.1%}  ({pr.confidence:.0%} CI {pr.lower:.1%}–{pr.upper:.1%}, "
        f"n={pr.n}; {s.n_errored} errored)"
    )
    for key, est in sorted(s.slices.items()):
        print(f"    {key:<24} {est.value:6.1%}  [{est.lower:.1%}, {est.upper:.1%}]  n={est.n}")
    if s.usage.total_tokens:
        print(f"  usage      {s.usage.total_tokens:,} tokens, ${s.usage.cost_usd:.4f}")
    print(f"  saved to   {path}")
    return 0


def cmd_diff(args: argparse.Namespace, settings: Settings) -> int:
    a = find_baseline(settings.data_dir, args.a)
    b = find_baseline(settings.data_dir, args.b)
    d = diff_baselines(a, b, seed=settings.global_seed)
    if args.json:
        _emit(d.model_dump(mode="json"))
        return 0
    if not d.same_dataset:
        print("warning: baselines are on different dataset fingerprints; comparing shared cases")
    print(f"{a.agent_spec} → {b.agent_spec} on {d.n_paired} paired cases")
    print(
        f"  pass rate  {d.pass_rate_a:.1%} → {d.pass_rate_b:.1%}  Δ {d.delta:+.1%} "
        f"(95% CI {d.delta_lower:+.1%}…{d.delta_upper:+.1%})"
    )
    print(
        f"  McNemar p={d.mcnemar_p:.4f}   regressions {len(d.regressions)}   fixes {len(d.fixes)}"
    )
    for s in d.strata:
        if s.delta:
            print(
                f"    {s.stratum:<24} {s.pass_rate_a:6.1%} → {s.pass_rate_b:6.1%}  "
                f"({s.delta:+.1%}, n={s.n})"
            )
    return 0


def cmd_ingest(args: argparse.Namespace, settings: Settings) -> int:
    from golden_dataset.ingest import ingest

    name, version = _split_ref(args.dataset)
    repo = _repo(settings)
    loaded = repo.load(name, version)
    raw = Path(args.file).read_bytes()
    res = ingest(
        loaded,
        raw,
        version=args.version,
        source_name=Path(args.file).name,
        repo_root=_repo_root(args.repo_root),
        signing_key=_signing_key(settings),
    )
    for r in res.rejections:
        print(f"  rejected line {r.line}: {r.reason}")
    report = audit(res.result.dataset, res.result.manifest)
    if not report.passed:
        _print_audit(report.model_dump(mode="json"))
        return 1
    out = write(res.result, repo.local_root / name / args.version)
    print(
        f"ingested {len(res.accepted)} cases ({len(res.rejections)} rejected) → "
        f"{name}@{args.version} at {out}"
    )
    return 0


def cmd_pii_bench(args: argparse.Namespace, settings: Settings) -> int:
    from golden_dataset.pii_bench import run_benchmark

    rep = run_benchmark(n_docs=args.docs, seed=args.seed)
    if args.json:
        _emit(
            {
                "n_docs": rep.n_docs,
                "recall": rep.recall,
                "precision": rep.precision,
                "per_type": {
                    str(t): {
                        "planted": s.planted,
                        "found": s.found,
                        "false_positives": s.false_positives,
                        "recall": s.recall,
                    }
                    for t, s in rep.per_type.items()
                },
            }
        )
    else:
        for t, s in sorted(rep.per_type.items(), key=lambda kv: str(kv[0])):
            print(
                f"  {t!s:<16} recall {s.recall:7.2%}  planted {s.planted:>5}  "
                f"found {s.found:>5}  false+ {s.false_positives}"
            )
        print(f"overall recall {rep.recall:.4f}  precision {rep.precision:.4f}")
    ok = rep.recall >= args.min_recall
    if not ok:
        print(f"recall below {args.min_recall}", file=sys.stderr)
    return 0 if ok else 1


def cmd_probe(args: argparse.Namespace, settings: Settings) -> int:
    from evalkit.providers import provider_for_model
    from golden_dataset.contamination import probe_canary

    name, version = _split_ref(args.dataset)
    m = _repo(settings).load(name, version).manifest
    res = asyncio.run(
        probe_canary(provider_for_model(args.model), args.model, m.contamination.canary)
    )
    print(f"{res.model}: {'LEAKED — canary reproduced' if res.leaked else 'not reproduced'}")
    return 1 if res.leaked else 0


def cmd_info(args: argparse.Namespace, settings: Settings) -> int:
    _emit(PROJECT.model_dump(mode="json"))
    return 0


# ── parser ────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="golden-dataset", description=PROJECT.title)
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="generate, scrub, decontaminate, sample and write")
    b.add_argument("--config", help="JSON file of BuildConfig overrides")
    b.add_argument("--name")
    b.add_argument("--version")
    b.add_argument("--seed", type=int)
    b.add_argument("--size", type=int)
    b.add_argument("--out", help="output directory (default: <data_dir>/datasets/<name>/<ver>)")
    b.add_argument(
        "--release", action="store_true", help="write into the package's committed data directory"
    )
    b.add_argument("--repo-root", help="root for reference-corpus globs (default: git root)")
    b.set_defaults(fn=cmd_build)

    r = sub.add_parser("reproduce", help="rebuild from the manifest and compare bytes")
    r.add_argument("dataset", nargs="?", default=DEFAULT_DATASET, help="name[@version]")
    r.add_argument("--repo-root")
    r.set_defaults(fn=cmd_reproduce)

    a = sub.add_parser("audit", help="run integrity and quality checks")
    a.add_argument("dataset", nargs="?", default=DEFAULT_DATASET, help="name[@version]")
    a.add_argument("--json", action="store_true")
    a.set_defaults(fn=cmd_audit)

    ls = sub.add_parser("list", help="list available datasets")
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(fn=cmd_list)

    sh = sub.add_parser("show", help="print a dataset manifest")
    sh.add_argument("dataset", nargs="?", default=DEFAULT_DATASET)
    sh.set_defaults(fn=cmd_show)

    bl = sub.add_parser("baseline", help="run a baseline agent over a split")
    bl.add_argument("dataset", nargs="?", default=DEFAULT_DATASET)
    bl.add_argument(
        "--agent", required=True, help="oracle | noisy:<rate> | model:<model-id>[@<effort>]"
    )
    bl.add_argument("--split", default="test", choices=[*(s.value for s in Split), "all"])
    bl.add_argument("--seed", type=int)
    bl.add_argument("--concurrency", type=int, default=8)
    bl.add_argument("--timeout", type=float, default=300.0)
    bl.add_argument("--no-store", action="store_true", help="don't record in the run store")
    bl.add_argument("--json", action="store_true")
    bl.set_defaults(fn=cmd_baseline)

    d = sub.add_parser("diff", help="paired comparison of two baselines")
    d.add_argument("a", help="baseline run id (before)")
    d.add_argument("b", help="baseline run id (after)")
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_diff)

    ing = sub.add_parser("ingest", help="add external cases as a new version")
    ing.add_argument("dataset", help="base name[@version]")
    ing.add_argument("file", help="JSONL of IngestRecord rows")
    ing.add_argument("--version", required=True, help="new semantic version")
    ing.add_argument("--repo-root")
    ing.set_defaults(fn=cmd_ingest)

    pb = sub.add_parser("pii-bench", help="measure scrubber recall/precision")
    pb.add_argument("--docs", type=int, default=1000)
    pb.add_argument("--seed", type=int, default=0)
    pb.add_argument("--min-recall", type=float, default=0.99)
    pb.add_argument("--json", action="store_true")
    pb.set_defaults(fn=cmd_pii_bench)

    pr = sub.add_parser("probe-canary", help="ask a model to complete the dataset canary")
    pr.add_argument("dataset", nargs="?", default=DEFAULT_DATASET)
    pr.add_argument("--model", required=True)
    pr.set_defaults(fn=cmd_probe)

    sub.add_parser("info", help="print project metadata as JSON").set_defaults(fn=cmd_info)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(
        settings.log_level if args.command != "info" else "WARNING", settings.log_format
    )
    try:
        return int(args.fn(args, settings))
    except (
        DatasetNotFoundError,
        AgentSpecError,
        LookupError,
        ValueError,
        BuildError,
        IntegrityError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
