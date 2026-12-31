"""Self-test: does the miner find what is planted, and does the gate hold?

The synthetic label set has known gaps between rubric v1 and the experts
(:data:`~disagreement_miner.rubric.PLANTED_GAPS`) and one criterion on which
the experts themselves split (:data:`~disagreement_miner.rubric.CONTESTED`).
The miner is never told about either; this module checks it finds them. Each
check states what it would catch if it failed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from disagreement_miner import labels as label_store
from disagreement_miner.agreement import cohen_kappa, fleiss_kappa, krippendorff_alpha
from disagreement_miner.features import extract
from disagreement_miner.judge import OfflineJudge
from disagreement_miner.mining import CONTESTED_BELOW, build_cells
from disagreement_miner.rubric import CONTESTED, PLANTED_GAPS, V1, Clause, Condition
from disagreement_miner.rubric_draft import Edit, Proposal, apply, evaluate, judge_scores
from disagreement_miner.schemas import LabelSet
from disagreement_miner.study import Study, StudyConfig, assign_splits, run_study
from evalkit.config import get_settings
from evalkit.schemas._base import Contract

FOUND_SHARE = 0.8
"""Share of a gap's mining disagreements that must sit in one actionable cluster."""
FIXED_SHARE = 0.8
"""Share of a gap's held-out test disagreements the final rubric must fix."""


class MinerCheck(Contract):
    name: str
    passed: bool
    detail: str
    catches: str
    seconds: float


class MinerSelfTest(Contract):
    created_at: str = ""
    seed: int = 0
    items: int = 0
    passed: bool
    checks: list[MinerCheck]
    study_id: str | None = None


def _timed(name: str, catches: str, fn: Callable[[], tuple[bool, str]]) -> MinerCheck:
    t = time.perf_counter()
    try:
        ok, detail = fn()
    except Exception as exc:
        ok, detail = False, f"check raised {type(exc).__name__}: {exc}"
    return MinerCheck(
        name=name,
        passed=ok,
        detail=detail,
        catches=catches,
        seconds=round(time.perf_counter() - t, 2),
    )


def _truth(ls: LabelSet, spec: str) -> set[str]:
    key, value = spec.split("=")
    return {i.id for i in ls.items if i.truth.get(key) == value}


# ------------------------------------------------------------------- checks


def textbook() -> tuple[bool, str]:
    # Cohen: 50 items, 20 yes/yes, 5 yes/no, 10 no/yes, 15 no/no → κ = 0.4.
    a = [1] * 25 + [0] * 25
    b = [1] * 20 + [0] * 5 + [1] * 10 + [0] * 15
    ck = cohen_kappa(a, b, weights="none", k=2)
    # Fleiss (1971) worked example: 10 subjects, 14 raters, 5 categories → 0.210.
    fk = fleiss_kappa(
        [
            [0, 0, 0, 0, 14],
            [0, 2, 6, 4, 2],
            [0, 0, 3, 5, 6],
            [0, 3, 9, 2, 0],
            [2, 2, 8, 1, 1],
            [7, 7, 0, 0, 0],
            [3, 2, 6, 3, 0],
            [2, 5, 3, 2, 2],
            [6, 5, 2, 1, 0],
            [0, 2, 2, 3, 7],
        ]
    )
    # Krippendorff (2011) reliability data: 4 coders, 12 units, values 1–5, gaps.
    coders = [
        [1, 2, 3, 3, 2, 1, 4, 1, 2, None, None, None],
        [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, None, 3],
        [None, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, None],
        [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, None],
    ]
    units = [[None if (v := c[u]) is None else v - 1 for c in coders] for u in range(12)]
    got = {
        "cohen": (ck, 0.400),
        "fleiss": (fk, 0.210),
        "alpha nominal": (krippendorff_alpha(units, "nominal", 5), 0.743),
        "alpha ordinal": (krippendorff_alpha(units, "ordinal", 5), 0.815),
        "alpha interval": (krippendorff_alpha(units, "interval", 5), 0.849),
    }
    ok = all(abs(v - want) < 0.0015 for v, want in got.values())
    return ok, "; ".join(f"{k} {v:.3f} (published {w:.3f})" for k, (v, w) in got.items())


def gaps_found(study: Study, ls: LabelSet) -> tuple[bool, str]:
    first = study.rounds[0]
    splits = assign_splits([i.id for i in ls.items], study.config.seed)
    v1 = {(d.item_id, d.criterion): d for d in study.disagreements}
    lines, ok = [], True
    for gap, spec in PLANTED_GAPS.items():
        ids = _truth(ls, spec["truth"])
        crit, direction = spec["criterion"], spec["direction"]
        target = {
            i
            for i in ids
            if splits[i] == "mining"
            and (row := v1.get((i, crit))) is not None
            and row.v1_kind == direction
        }
        best_share, best_id = 0.0, "none"
        for c in first.clusters:
            if c.criterion != crit or c.direction != direction or c.status != "actionable":
                continue
            share = len(target & set(c.cells)) / len(target) if target else 0.0
            if share > best_share:
                best_share, best_id = share, c.id
        passed = bool(target) and best_share >= FOUND_SHARE
        ok &= passed
        lines.append(f"{gap}: {best_share:.0%} of {len(target)} in {best_id}")
    return ok, "; ".join(lines)


def contested_routed(study: Study) -> tuple[bool, str]:
    crit = CONTESTED["criterion"]
    clusters = [c for r in study.rounds for c in r.clusters if c.criterion == crit]
    contested = [c for c in clusters if c.status == "contested"]
    edited = [
        p.id
        for r in study.rounds
        for p in r.proposals
        if p.criterion == crit and p.decision == "accepted"
    ]
    changed = study.final_rubric.criterion(crit) != V1.criterion(crit)
    ok = (
        bool(contested)
        and not edited
        and not changed
        and all((c.human_pairwise or 0) < CONTESTED_BELOW for c in contested)
    )
    first = contested[0] if contested else None
    return ok, (
        f"{len(contested)} contested cluster(s) on {crit}"
        + (
            f" ({first.size} cells, expert pairwise agreement {first.human_pairwise:.2f})"
            if first and first.human_pairwise is not None
            else ""
        )
        + f"; accepted edits on {crit}: {len(edited)}; rubric changed: {changed}"
    )


def gaps_fixed(study: Study, ls: LabelSet) -> tuple[bool, str]:
    lines, ok = [], True
    rows = {(d.item_id, d.criterion): d for d in study.disagreements if d.split == "test"}
    for gap, spec in PLANTED_GAPS.items():
        ids = _truth(ls, spec["truth"])
        crit, direction = spec["criterion"], spec["direction"]
        hit = [r for (i, c), r in rows.items() if i in ids and c == crit and r.v1_kind == direction]
        fixed = sum(1 for r in hit if r.final_kind == "agree")
        share = fixed / len(hit) if hit else 0.0
        passed = bool(hit) and share >= FIXED_SHARE
        ok &= passed
        lines.append(f"{gap}: {fixed}/{len(hit)} fixed on test")
    return ok, "; ".join(lines)


def held_out_lift(study: Study) -> tuple[bool, str]:
    crits = sorted({g["criterion"] for g in PLANTED_GAPS.values()})
    rows = {f.criterion: f for f in study.final}
    ok = all(c in rows and rows[c].lift.lower > 0 for c in crits)
    return ok, "; ".join(
        f"{c} κ {rows[c].kappa_v1:.2f} → {rows[c].kappa_final:.2f} "
        f"(95% [{rows[c].lift.lower:+.2f}, {rows[c].lift.upper:+.2f}], n={rows[c].n})"
        for c in crits
        if c in rows
    )


def gate_rejects(study: Study, ls: LabelSet) -> tuple[bool, str]:
    """A harmful and a noise proposal, gated exactly as the study gates."""
    seed = study.config.seed
    splits = assign_splits([i.id for i in ls.items], seed)
    val = [i for i in ls.items if splits[i.id] == "validation"]
    judge = OfflineJudge()
    before, _, _ = judge_scores(judge, val, V1)
    cells = build_cells(
        ls.human_labels,
        [lab for lab in judge.judge(val, V1).labels],
        {i.id for i in val},
    )
    cons = {(c.item_id, c.criterion): int(c.consensus) for c in cells if c.consensus is not None}
    words = sorted(extract(i).get("word_count") or 0 for i in val)
    median = float(words[len(words) // 2])
    cases = {
        "harmful": Edit(
            kind="add_clause",
            criterion="grounding",
            clause=Clause(id="harm", effect=0, when=[Condition(feature="states_price")]),
        ),
        "noise": Edit(
            kind="add_clause",
            criterion="handling",
            clause=Clause(
                id="noise", effect=1, when=[Condition(feature="word_count", op="ge", value=median)]
            ),
        ),
    }
    lines, ok = [], True
    for name, edit in cases.items():
        p = Proposal(
            id=name,
            cluster_id="selftest",
            criterion=edit.criterion,
            drafter="selftest",
            edits=[edit],
            summary=[edit.text(V1)],
            rationale="",
            mining_kappa_before=0.0,
        )
        cand = apply(V1, [edit], f"v1+{name}")
        after, _, _ = judge_scores(judge, val, cand)
        out = evaluate(p, V1, cand, before, after, cons, "validation", seed=seed)
        ok &= out.decision == "rejected"
        lines.append(f"{name} ({edit.text(V1)}): {out.decision} — {out.reason}")
    return ok, "; ".join(lines)


def no_leakage(study: Study, ls: LabelSet) -> tuple[bool, str]:
    splits = assign_splits([i.id for i in ls.items], study.config.seed)
    in_clusters = {i for r in study.rounds for c in r.clusters for i in c.cells}
    outside = sorted(i for i in in_clusters if splits[i] != "mining")
    evals = [p.evaluation for r in study.rounds for p in r.proposals if p.evaluation]
    bad_split = [e.split for e in evals if e.split != "validation"]
    n_test = study.splits["test"]
    final_n = max((f.n for f in study.final), default=0)
    ok = not outside and not bad_split and 0 < final_n <= n_test
    return ok, (
        f"{len(in_clusters)} clustered items, {len(outside)} outside mining; "
        f"{len(evals)} proposals gated, all on validation: {not bad_split}; "
        f"final report on {final_n} of {n_test} test items"
    )


def deterministic(study: Study, ls: LabelSet, data_dir: Path | None) -> tuple[bool, str]:
    again = run_study(study.config, labelset=ls, data_dir=data_dir)
    same_rubric = again.final_rubric.fingerprint == study.final_rubric.fingerprint
    same_rows = [(d.item_id, d.criterion, d.final_score) for d in again.disagreements] == [
        (d.item_id, d.criterion, d.final_score) for d in study.disagreements
    ]
    same_final = [(f.kappa_v1, f.kappa_final, f.lift.lower) for f in again.final] == [
        (f.kappa_v1, f.kappa_final, f.lift.lower) for f in study.final
    ]
    regen = label_store.synthetic(len(ls.items), study.config.seed, study.config.per_item)
    same_set = regen.fingerprint == ls.fingerprint
    ok = same_rubric and same_rows and same_final and same_set
    return ok, (
        f"label set {same_set}, final rubric {same_rubric}, explorer rows {same_rows}, "
        f"test statistics {same_final}"
    )


def noisy_annotator(study: Study) -> tuple[bool, str]:
    flagged = sorted(a.annotator_id for a in study.annotators if a.flagged)
    rows = ", ".join(
        f"{a.annotator_id} {a.agreement_with_others:.3f}"
        for a in study.annotators
        if a.agreement_with_others is not None
    )
    return flagged == ["ann_new"], f"flagged {flagged or 'none'}; agreement with others: {rows}"


def ingestion_roundtrip(ls: LabelSet) -> tuple[bool, str]:
    small = LabelSet.model_validate(
        ls.model_dump()
        | {
            "items": ls.items[:40],
            "human_labels": [
                h for h in ls.human_labels if h.item_id in {i.id for i in ls.items[:40]}
            ],
            "judge_labels": [],
        }
    )

    def key(s: LabelSet, strip: str = "") -> list[tuple[str, str, str, int, str]]:
        return sorted(
            (h.item_id, h.annotator_id.removeprefix(strip), h.criterion, h.score, h.rationale)
            for h in s.human_labels
        )

    want = key(small)
    native, r1 = label_store.from_native(label_store.to_native(small), "rt")
    a, b = label_store.to_csv(small)
    from_csv, r2 = label_store.from_csv(a, b, "rt")
    studio, r3 = label_store.from_label_studio(label_store.to_label_studio(small), "rt")
    results = {
        "native": (key(native) == want, r1),
        "csv": (key(from_csv) == want, r2),
        "label-studio": (key(studio, "ls-") == want, r3),
    }
    ok = all(same and not rep.skipped for same, rep in results.values())
    return ok, f"{len(want)} labels; " + "; ".join(
        f"{k}: {'identical' if same else 'DIFFERENT'}, {len(rep.skipped)} skipped"
        for k, (same, rep) in results.items()
    )


# ------------------------------------------------------------------- runner


def selftest(
    seed: int = 7,
    items: int = 600,
    progress: Callable[[str], None] | None = None,
    data_dir: Path | None = None,
) -> MinerSelfTest:
    say = progress or (lambda _m: None)
    checks: list[MinerCheck] = []

    def add(name: str, catches: str, fn: Callable[[], tuple[bool, str]]) -> None:
        say(name)
        checks.append(_timed(name, catches, fn))

    add(
        "Agreement statistics match published values",
        "a wrong κ or α formula, which would make every other number here meaningless",
        textbook,
    )
    say("building the synthetic label set and running a study")
    ls = label_store.synthetic(items, seed, 3)
    study = run_study(StudyConfig(items=items, seed=seed), labelset=ls, data_dir=data_dir)
    add(
        "Every planted gap lands in one actionable cluster",
        "clustering that scatters one cause across clusters, or merges it into noise",
        lambda: gaps_found(study, ls),
    )
    add(
        "Contested criterion goes to people, not to the rubric",
        "a miner that 'fixes' a genuine expert split by siding with whoever is louder",
        lambda: contested_routed(study),
    )
    add(
        "Final rubric fixes each gap on held-out items",
        "revisions that fit the mining split but do not carry over",
        lambda: gaps_fixed(study, ls),
    )
    add(
        "Held-out κ lift excludes zero on every gap criterion",
        "a reported improvement that is within resampling noise",
        lambda: held_out_lift(study),
    )
    add(
        "Gate rejects a harmful and a noise revision",
        "a gate that accepts any edit, or one whose interval is too loose",
        lambda: gate_rejects(study, ls),
    )
    add(
        "No leakage between mining, validation and test",
        "clusters built from, or rules fitted to, the items used to judge them",
        lambda: no_leakage(study, ls),
    )
    add(
        "Deterministic",
        "hidden randomness in generation, clustering, drafting or bootstraps",
        lambda: deterministic(study, ls, data_dir),
    )
    add(
        "Careless annotator is flagged, and only them",
        "annotator statistics that cannot tell noise from a different opinion",
        lambda: noisy_annotator(study),
    )
    add(
        "Ingestion round-trips (native, CSV, Label Studio)",
        "importers that drop, rename or re-score labels",
        lambda: ingestion_roundtrip(ls),
    )
    return MinerSelfTest(
        created_at=label_store.now(),
        seed=seed,
        items=items,
        passed=all(c.passed for c in checks),
        checks=checks,
        study_id=study.id,
    )


def selftest_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "disagreement-miner" / "selftest.json"


def save_selftest(report: MinerSelfTest, data_dir: Path | None = None) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2))
    return path


def load_selftest(data_dir: Path | None = None) -> MinerSelfTest | None:
    path = selftest_path(data_dir)
    return MinerSelfTest.model_validate_json(path.read_text()) if path.is_file() else None
