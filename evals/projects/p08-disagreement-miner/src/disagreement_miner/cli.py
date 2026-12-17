"""Command-line entry point for Project 08.

``disagreement-miner generate``   build and save the synthetic label set
``disagreement-miner ingest``     import labels (native JSON, CSV, Label Studio)
``disagreement-miner study``      mine, draft, gate, and report on held-out items
``disagreement-miner studies``    list saved studies
``disagreement-miner rubric``     print v1, or a study's final rubric
``disagreement-miner export``     write a label set or a study's disagreements
``disagreement-miner selftest``   check the miner against the planted gaps
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

from disagreement_miner import PROJECT
from disagreement_miner import labels as label_store
from disagreement_miner.judge import LiveUnavailable
from disagreement_miner.rubric import V1
from disagreement_miner.selftest import save_selftest, selftest
from disagreement_miner.study import (
    StudyConfig,
    list_studies,
    load_study,
    run_study,
    save_study,
)


def _err(msg: str) -> int:
    sys.stderr.write(f"error: {msg}\n")
    return 2


def _print(obj: object) -> None:
    json.dump(obj, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")


def _say(msg: str) -> None:
    sys.stderr.write(f"· {msg}\n")


def _generate(a: argparse.Namespace) -> int:
    ls = label_store.synthetic(a.items, a.seed, a.per_item)
    path = label_store.save(ls)
    _print(label_store.summarize(ls).model_dump(mode="json") | {"path": str(path)})
    return 0


def _ingest(a: argparse.Namespace) -> int:
    try:
        if a.format == "native":
            ls, rep = label_store.from_native(json.loads(Path(a.file).read_text()), a.name)
        elif a.format == "csv":
            if not a.labels:
                return _err("--labels <labels.csv> is required with --format csv")
            ls, rep = label_store.from_csv(
                Path(a.file).read_text(), Path(a.labels).read_text(), a.name
            )
        else:
            data = json.loads(Path(a.file).read_text())
            if not isinstance(data, list):
                return _err("a Label Studio export is a JSON list of tasks")
            ls, rep = label_store.from_label_studio(data, a.name)
        if a.judge:
            judged, bad = label_store.judge_jsonl(Path(a.judge).read_text())
            ls = label_store.attach_judge(ls, judged)
            rep = rep.model_copy(update={"skipped": [*rep.skipped, *bad]})
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return _err(str(exc))
    path = label_store.save(ls)
    _print(
        {
            "labelset": label_store.summarize(ls).model_dump(mode="json"),
            "report": rep.model_dump(mode="json"),
            "path": str(path),
        }
    )
    return 0


def _study(a: argparse.Namespace) -> int:
    try:
        config = StudyConfig(
            dataset=a.dataset,
            items=a.items,
            per_item=a.per_item,
            seed=a.seed,
            judge=a.judge,
            drafter=a.drafter,
            rounds=a.rounds,
        )
        study = run_study(config, progress=_say)
    except LiveUnavailable as exc:
        return _err(str(exc))
    except ValueError as exc:
        return _err(str(exc))
    path = save_study(study)
    for w in study.warnings:
        _say(f"warning: {w}")
    rows = [
        {
            "criterion": f.criterion,
            "n": f.n,
            "kappa_v1": round(f.kappa_v1, 3),
            "kappa_final": round(f.kappa_final, 3),
            "lift_95": [round(f.lift.lower, 3), round(f.lift.upper, 3)],
            "human_alpha": round(f.human_alpha.value, 3) if f.human_alpha else None,
            "changed": f.changed,
        }
        for f in study.final
    ]
    _print(
        {
            "id": study.id,
            "path": str(path),
            "final_version": study.final_rubric.version,
            "rounds": [
                {
                    "index": r.index,
                    "version": r.rubric_version,
                    "adopted": r.adopted,
                    "proposals": {p.id: p.decision for p in r.proposals},
                }
                for r in study.rounds
            ],
            "test": rows,
        }
    )
    return 0


def _rubric(a: argparse.Namespace) -> int:
    if a.study:
        s = load_study(a.study)
        if s is None:
            return _err(f"study {a.study!r} not found")
        rubrics = {r.version: r for r in s.rubrics}
        r = rubrics.get(a.version or s.final_rubric.version)
        if r is None:
            return _err(f"version {a.version!r} not in study; have {sorted(rubrics)}")
    else:
        r = V1
    sys.stdout.write(r.render() + "\n" if not a.json else r.model_dump_json(indent=2) + "\n")
    return 0


def _export(a: argparse.Namespace) -> int:
    out = Path(a.out)
    if a.what == "labelset":
        ls = label_store.load(a.id)
        if ls is None:
            return _err(f"label set {a.id!r} not found")
        if a.format == "native":
            out.write_text(json.dumps(label_store.to_native(ls), indent=2))
        elif a.format == "label-studio":
            out.write_text(json.dumps(label_store.to_label_studio(ls), indent=2))
        else:
            items, labels = label_store.to_csv(ls)
            out.mkdir(parents=True, exist_ok=True)
            (out / "items.csv").write_text(items)
            (out / "labels.csv").write_text(labels)
    else:
        s = load_study(a.id)
        if s is None:
            return _err(f"study {a.id!r} not found")
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            [
                "item_id",
                "criterion",
                "split",
                "consensus",
                "human",
                "v1_score",
                "final_score",
                "v1_kind",
                "final_kind",
                "cluster_id",
                "v1_rationale",
                "final_rationale",
            ]
        )
        for d in s.disagreements:
            w.writerow(
                [
                    d.item_id,
                    d.criterion,
                    d.split,
                    d.consensus,
                    " ".join(map(str, d.human)),
                    d.v1_score,
                    d.final_score,
                    d.v1_kind,
                    d.final_kind,
                    d.cluster_id or "",
                    d.v1_rationale,
                    d.final_rationale,
                ]
            )
        out.write_text(buf.getvalue())
    _say(f"wrote {out}")
    return 0


def _selftest(a: argparse.Namespace) -> int:
    report = selftest(seed=a.seed, items=a.items, progress=_say)
    save_selftest(report)
    for c in report.checks:
        sys.stdout.write(f"{'PASS' if c.passed else 'FAIL'}  {c.name}\n      {c.detail}\n")
    sys.stdout.write(f"\n{'all checks passed' if report.passed else 'SELF-TEST FAILED'}\n")
    return 0 if report.passed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="disagreement-miner", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")

    g = sub.add_parser("generate", help="build and save the synthetic label set")
    g.add_argument("--items", type=int, default=600)
    g.add_argument("--per-item", type=int, default=3)
    g.add_argument("--seed", type=int, default=7)

    i = sub.add_parser("ingest", help="import a label set")
    i.add_argument("file", help="native JSON, items.csv, or a Label Studio JSON export")
    i.add_argument("--format", choices=["native", "csv", "label-studio"], default="native")
    i.add_argument("--labels", help="labels.csv (with --format csv)")
    i.add_argument("--judge", help="judge labels as JSON lines, to mine without re-judging")
    i.add_argument("--name", required=True)

    s = sub.add_parser("study", help="mine, draft and gate revisions; report on test items")
    s.add_argument("--dataset", default="synthetic", help="'synthetic' or a label set id")
    s.add_argument("--items", type=int, default=600)
    s.add_argument("--per-item", type=int, default=3)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--judge", default="offline", help="offline | live:<model> | ingested")
    s.add_argument("--drafter", default="offline", help="offline | live:<model>")
    s.add_argument("--rounds", type=int, default=4)

    sub.add_parser("studies", help="list saved studies")
    sub.add_parser("datasets", help="list saved label sets")

    r = sub.add_parser("rubric", help="print rubric v1, or a version from a study")
    r.add_argument("--study")
    r.add_argument("--version")
    r.add_argument("--json", action="store_true")

    e = sub.add_parser("export", help="export a label set or a study's disagreements")
    e.add_argument("what", choices=["labelset", "disagreements"])
    e.add_argument("id")
    e.add_argument(
        "--format",
        choices=["native", "csv", "label-studio"],
        default="native",
        help="label set format (csv writes a directory)",
    )
    e.add_argument("--out", required=True)

    t = sub.add_parser("selftest", help="check the miner finds the planted gaps")
    t.add_argument("--seed", type=int, default=7)
    t.add_argument("--items", type=int, default=600)

    a = parser.parse_args(argv)
    if a.command == "info":
        _print(PROJECT.model_dump(mode="json"))
        return 0
    if a.command == "generate":
        return _generate(a)
    if a.command == "ingest":
        return _ingest(a)
    if a.command == "study":
        return _study(a)
    if a.command == "studies":
        _print([x.model_dump(mode="json") for x in list_studies()])
        return 0
    if a.command == "datasets":
        _print([x.model_dump(mode="json") for x in label_store.list_sets()])
        return 0
    if a.command == "rubric":
        return _rubric(a)
    if a.command == "export":
        return _export(a)
    return _selftest(a)


if __name__ == "__main__":
    raise SystemExit(main())
