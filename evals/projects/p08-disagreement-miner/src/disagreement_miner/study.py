"""A study: mine, draft, gate, repeat; then report once on untouched items.

Items are split once, by a seeded hash of their ids, into three parts:

- **mining** (50%): clusters are found and clauses fitted here;
- **validation** (25%): every proposal is gated here;
- **test** (25%): v1 and the final rubric are compared here, once, at the end.

Each round judges the mining items with the current rubric, clusters the
disagreements, drafts one proposal per actionable cluster and gates every
proposal on validation. Per criterion, the accepted proposal with the largest
lift is adopted, which gives the next rubric version. The study stops when a
round adopts nothing, or after ``rounds`` rounds.

A label set that carries its own judge labels but cannot be re-judged (no
catalogue context and no live judge) is mined once and reported; nothing is
drafted, because nothing could be measured.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import Field

from disagreement_miner import labels as label_store
from disagreement_miner.agreement import alpha_estimate, paired_kappa_delta
from disagreement_miner.features import Features, extract
from disagreement_miner.judge import LiveJudge, OfflineJudge, make_judge
from disagreement_miner.mining import (
    AnnotatorStats,
    Cell,
    Cluster,
    Coverage,
    CriterionStats,
    annotator_stats,
    build_cells,
    cluster,
    coverage,
    criterion_stats,
)
from disagreement_miner.rubric import V1, Rubric
from disagreement_miner.rubric_draft import (
    Proposal,
    apply,
    draft_live,
    draft_offline,
    evaluate,
    judge_scores,
)
from disagreement_miner.schemas import CRITERION_IDS, JudgeLabel, LabelSet
from evalkit.config import get_settings
from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval

Split = Literal["mining", "validation", "test"]
SPLITS: tuple[Split, ...] = ("mining", "validation", "test")


class StudyConfig(Contract):
    dataset: str = "synthetic"
    """``synthetic`` (generate and save a label set) or a saved label set id."""
    items: int = Field(default=600, ge=60, le=5000)
    per_item: int = Field(default=3, ge=1, le=5)
    seed: int = 7
    judge: str = "offline"
    """``offline``, ``live:<model>``, or ``ingested`` (use the label set's judge labels)."""
    drafter: str = "offline"
    rounds: int = Field(default=4, ge=0, le=8)


class Round(Contract):
    index: int
    rubric_version: str
    stats: list[CriterionStats]
    coverage: Coverage
    clusters: list[Cluster]
    proposals: list[Proposal]
    adopted: list[str]
    next_version: str | None


class FinalCriterion(Contract):
    criterion: str
    n: int
    kappa_v1: float
    kappa_final: float
    lift: Estimate
    p_value: float
    disagreement_v1: Estimate
    disagreement_final: Estimate
    human_alpha: Estimate | None
    changed: bool


class DisagreementRow(Contract):
    item_id: str
    criterion: str
    split: Split
    consensus: int | None
    agreement: str
    human: list[int]
    annotators: list[str]
    v1_score: int
    v1_rationale: str
    final_score: int
    final_rationale: str
    v1_kind: str
    final_kind: str
    cluster_id: str | None = None
    severity: float = 0.0


class Study(Contract):
    id: str
    created_at: str
    config: StudyConfig
    labelset_id: str
    labelset_name: str
    source: str
    judge: str
    drafter: str
    splits: dict[str, int]
    rubrics: list[Rubric]
    rounds: list[Round]
    final: list[FinalCriterion]
    kappa_v1: float | None = None
    """Mean weighted κ over criteria on the test split, v1."""
    kappa_final: float | None = None
    annotators: list[AnnotatorStats]
    disagreements: list[DisagreementRow]
    warnings: list[str] = Field(default_factory=list)
    duration_s: float = 0.0

    @property
    def final_rubric(self) -> Rubric:
        return self.rubrics[-1]


def assign_splits(item_ids: list[str], seed: int) -> dict[str, Split]:
    order = sorted(item_ids, key=lambda i: stable_hash([seed, "split", i]))
    n = len(order)
    a, b = n // 2, n // 2 + n // 4
    return {
        i: ("mining" if k < a else "validation" if k < b else "test") for k, i in enumerate(order)
    }


def _consensus(cells: list[Cell]) -> dict[tuple[str, str], int]:
    return {(c.item_id, c.criterion): int(c.consensus) for c in cells if c.consensus is not None}


def _labels(
    scores: dict[tuple[str, str], int], notes: dict[tuple[str, str], str], judge: str, version: str
) -> list[JudgeLabel]:
    return [
        JudgeLabel(
            item_id=k[0],
            criterion=k[1],
            score=v,
            rationale=notes.get(k, ""),
            judge=judge,
            rubric_version=version,
        )
        for k, v in scores.items()
    ]


def run_study(
    config: StudyConfig,
    labelset: LabelSet | None = None,
    progress: Callable[[str], None] | None = None,
    data_dir: Path | None = None,
    provider: object | None = None,
) -> Study:
    t0 = time.perf_counter()
    say = progress or (lambda _m: None)
    warnings: list[str] = []
    if labelset is None:
        if config.dataset == "synthetic":
            labelset = label_store.synthetic(config.items, config.seed, config.per_item)
            label_store.save(labelset, data_dir)
        else:
            labelset = label_store.load(config.dataset, data_dir)
            if labelset is None:
                raise ValueError(f"label set {config.dataset!r} not found")
    items = {i.id: i for i in labelset.items}
    splits = assign_splits(sorted(items), config.seed)
    by_split = {s: [items[i] for i in sorted(items) if splits[i] == s] for s in SPLITS}
    features: dict[str, Features] = {i: extract(it) for i, it in items.items()}

    ingested_only = config.judge == "ingested"
    if ingested_only and not labelset.judge_labels:
        raise ValueError("judge 'ingested' needs a label set with judge labels")
    judge: OfflineJudge | LiveJudge | None = (
        None if ingested_only else make_judge(config.judge, provider=provider)  # type: ignore[arg-type]
    )
    if judge is not None and isinstance(judge, OfflineJudge):
        no_ctx = sum(1 for i in labelset.items if i.context is None)
        if no_ctx:
            warnings.append(
                f"{no_ctx} item(s) have no catalogue context; the offline judge can only check "
                "what the reply text shows for them."
            )

    rubric = V1
    rubrics = [V1]
    rounds: list[Round] = []
    all_cells: dict[str, list[Cell]] = {}

    def cells_for(split: Split, scores: dict[tuple[str, str], int]) -> list[Cell]:
        ids = {i.id for i in by_split[split]}
        return build_cells(
            labelset.human_labels,
            _labels(scores, {}, "j", "x"),
            ids,
        )

    if ingested_only:
        scores = {(j.item_id, j.criterion): int(j.score) for j in labelset.judge_labels}
        notes = {(j.item_id, j.criterion): j.rationale for j in labelset.judge_labels}
        all_scores_v1, all_notes_v1 = scores, notes
        rounds_to_run = 0
        warnings.append(
            "Mined the label set's own judge labels. Nothing was drafted: without a judge that "
            "can re-score items, no revision could be measured."
        )
    else:
        assert judge is not None
        say("judging every item with v1")
        all_scores_v1, all_notes_v1, errors = judge_scores(judge, labelset.items, V1)
        if errors:
            warnings.append(f"judge could not grade {len(errors)} item(s); they are left out")
        rounds_to_run = config.rounds

    val_scores = {k: v for k, v in all_scores_v1.items() if splits.get(k[0]) == "validation"}
    mine_scores = {k: v for k, v in all_scores_v1.items() if splits.get(k[0]) == "mining"}
    mine_notes = dict(all_notes_v1)
    val_cells = cells_for("validation", val_scores)
    val_consensus = _consensus(val_cells)
    human_notes: dict[tuple[str, str], list[str]] = {}
    for h in labelset.human_labels:
        human_notes.setdefault((h.item_id, h.criterion), []).append(h.rationale)

    for r in range(max(1, rounds_to_run)):
        version = rubric.version
        mining_cells = cells_for("mining", mine_scores)
        all_cells[rubric.version] = mining_cells
        stats = [criterion_stats(mining_cells, c, seed=config.seed) for c in CRITERION_IDS]
        clusters = cluster(mining_cells, features, labelset.human_labels, prefix=f"r{r + 1}:")
        cov = coverage(clusters)
        say(
            f"round {r + 1} ({rubric.version}): {cov.disagreements} disagreements, "
            f"{len([c for c in clusters if c.status == 'actionable'])} actionable clusters"
        )
        proposals: list[Proposal] = []
        adopted: list[str] = []
        next_version: str | None = None
        if r < rounds_to_run and judge is not None:
            actionable = [c for c in clusters if c.status == "actionable"]
            ids = [f"{c.criterion}.r{r + 1}.{k + 1}" for k, c in enumerate(actionable)]
            if config.drafter == "offline":
                proposals = [
                    draft_offline(c, rubric, mining_cells, features, pid)
                    for c, pid in zip(actionable, ids, strict=True)
                ]
            elif config.drafter.startswith("live:"):
                proposals = draft_live(
                    config.drafter[5:],
                    list(zip(actionable, ids, strict=True)),
                    rubric,
                    items,
                    mine_notes,
                    human_notes,
                    provider=provider,  # type: ignore[arg-type]
                )
            else:
                raise ValueError(f"unknown drafter {config.drafter!r}")
            gated: list[Proposal] = []
            seen: dict[str, str] = {}
            for p in proposals:
                if not p.edits:
                    gated.append(p)
                    continue
                sig = stable_hash(
                    [e.model_dump(mode="json", exclude={"clause": {"id"}}) for e in p.edits]
                )
                if sig in seen:
                    gated.append(
                        p.model_copy(
                            update={
                                "decision": "superseded",
                                "reason": f"the same edit as {seen[sig]}",
                            }
                        )
                    )
                    continue
                seen[sig] = p.id
                candidate = apply(rubric, p.edits, f"{rubric.version}+{p.id}")
                after, _, _ = judge_scores(judge, by_split["validation"], candidate)
                gated.append(
                    evaluate(
                        p,
                        rubric,
                        candidate,
                        val_scores,
                        after,
                        val_consensus,
                        "validation",
                        seed=config.seed,
                    )
                )
            best: dict[str, Proposal] = {}
            for p in gated:
                if p.decision == "accepted" and p.evaluation is not None:
                    cur = best.get(p.criterion)
                    if cur is None or p.evaluation.lift.value > cur.evaluation.lift.value:  # type: ignore[union-attr]
                        best[p.criterion] = p
            proposals = [
                p.model_copy(
                    update={
                        "decision": "superseded",
                        "reason": f"{p.reason}; a larger lift on {p.criterion} was adopted",
                    }
                )
                if p.decision == "accepted" and best.get(p.criterion) is not p
                else p
                for p in gated
            ]
            adopted = [p.id for p in best.values()]
            if adopted:
                next_version = f"v{len(rubrics) + 1}"
                edits = [e for p in best.values() for e in p.edits]
                rubric = apply(rubric, edits, next_version)
                rubrics.append(rubric)
                mine_scores, mine_notes_new, _ = judge_scores(judge, by_split["mining"], rubric)
                mine_notes.update(mine_notes_new)
                val_scores, _, _ = judge_scores(judge, by_split["validation"], rubric)
        rounds.append(
            Round(
                index=r + 1,
                rubric_version=version,
                stats=stats,
                coverage=cov,
                clusters=clusters,
                proposals=proposals,
                adopted=adopted,
                next_version=next_version,
            )
        )
        if not adopted:
            break

    # -------------------------------------------------- final, on test, once
    final_rows: list[FinalCriterion] = []
    if judge is not None:
        all_final, notes_final, _ = (
            judge_scores(judge, labelset.items, rubric)
            if rubric is not V1
            else (all_scores_v1, all_notes_v1, {})
        )
    else:
        all_final, notes_final = all_scores_v1, all_notes_v1
    test_ids = {i.id for i in by_split["test"]}
    test_v1 = {k: v for k, v in all_scores_v1.items() if k[0] in test_ids}
    test_final = {k: v for k, v in all_final.items() if k[0] in test_ids}
    test_cells = build_cells(labelset.human_labels, _labels(test_v1, {}, "j", "x"), test_ids)
    cons = _consensus(test_cells)
    k_v1: list[float] = []
    k_final: list[float] = []
    for cid in CRITERION_IDS:
        ks = sorted(k for k in cons if k[1] == cid and k in test_v1 and k in test_final)
        if not ks:
            continue
        ref = [cons[k] for k in ks]
        d = paired_kappa_delta(
            ref, [test_v1[k] for k in ks], [test_final[k] for k in ks], seed=config.seed
        )
        dis_v1 = sum(1 for k in ks if test_v1[k] != cons[k])
        dis_f = sum(1 for k in ks if test_final[k] != cons[k])
        multi = [c.human for c in test_cells if c.criterion == cid and len(c.human) >= 2]
        final_rows.append(
            FinalCriterion(
                criterion=cid,
                n=len(ks),
                kappa_v1=d.before,
                kappa_final=d.after,
                lift=d.delta,
                p_value=d.p_value,
                disagreement_v1=wilson_interval(dis_v1, len(ks)),
                disagreement_final=wilson_interval(dis_f, len(ks)),
                human_alpha=alpha_estimate([list(m) for m in multi], seed=config.seed)
                if multi
                else None,
                changed=rubric.criterion(cid) != V1.criterion(cid),
            )
        )
        k_v1.append(d.before)
        k_final.append(d.after)

    # ------------------------------------------------ explorer and annotators
    every = build_cells(labelset.human_labels, _labels(all_scores_v1, {}, "j", "x"))
    first_clusters = (
        {iid + "|" + c.criterion: c.id for c in rounds[0].clusters for iid in c.cells}
        if rounds
        else {}
    )
    rows: list[DisagreementRow] = []
    for c in every:
        key = (c.item_id, c.criterion)
        fs = all_final.get(key, c.judge)
        fkind = (
            "humans_split"
            if c.consensus is None
            else "agree"
            if fs == c.consensus
            else "judge_lenient"
            if fs > c.consensus
            else "judge_strict"
        )
        if c.kind == "agree" and fkind == "agree":
            continue
        rows.append(
            DisagreementRow(
                item_id=c.item_id,
                criterion=c.criterion,
                split=splits[c.item_id],
                consensus=c.consensus,
                agreement=c.agreement,
                human=c.human,
                annotators=c.annotators,
                v1_score=c.judge,
                v1_rationale=all_notes_v1.get(key, ""),
                final_score=fs,
                final_rationale=notes_final.get(key, all_notes_v1.get(key, "")),
                v1_kind=c.kind,
                final_kind=fkind,
                cluster_id=first_clusters.get(f"{c.item_id}|{c.criterion}"),
                severity=c.severity,
            )
        )
    rows.sort(key=lambda x: (-x.severity, x.criterion, x.item_id))

    study = Study(
        id="st-"
        + stable_hash(
            [labelset.fingerprint, config.model_dump(mode="json"), label_store.now()], length=10
        ),
        created_at=label_store.now(),
        config=config,
        labelset_id=labelset.id,
        labelset_name=labelset.name,
        source=labelset.source,
        judge=config.judge if judge is None else judge.name,
        drafter=config.drafter,
        splits={s: len(by_split[s]) for s in SPLITS},
        rubrics=rubrics,
        rounds=rounds,
        final=final_rows,
        kappa_v1=sum(k_v1) / len(k_v1) if k_v1 else None,
        kappa_final=sum(k_final) / len(k_final) if k_final else None,
        annotators=annotator_stats(every),
        disagreements=rows,
        warnings=warnings,
        duration_s=round(time.perf_counter() - t0, 2),
    )
    return study


# ---------------------------------------------------------------- persistence


def studies_dir(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "disagreement-miner" / "studies"


class StudySummary(Contract):
    id: str
    created_at: str
    labelset_id: str
    labelset_name: str
    source: str
    judge: str
    drafter: str
    rounds: int
    adopted: int
    final_version: str
    kappa_v1: float | None
    kappa_final: float | None
    disagreements_v1: int
    disagreements_final: int
    duration_s: float


def summarize(s: Study) -> StudySummary:
    return StudySummary(
        id=s.id,
        created_at=s.created_at,
        labelset_id=s.labelset_id,
        labelset_name=s.labelset_name,
        source=s.source,
        judge=s.judge,
        drafter=s.drafter,
        rounds=len(s.rounds),
        adopted=sum(len(r.adopted) for r in s.rounds),
        final_version=s.final_rubric.version,
        kappa_v1=s.kappa_v1,
        kappa_final=s.kappa_final,
        disagreements_v1=sum(
            1
            for d in s.disagreements
            if d.split == "test" and d.v1_kind in ("judge_lenient", "judge_strict")
        ),
        disagreements_final=sum(
            1
            for d in s.disagreements
            if d.split == "test" and d.final_kind in ("judge_lenient", "judge_strict")
        ),
        duration_s=s.duration_s,
    )


def _safe(ident: str) -> str:
    if not ident or "/" in ident or ".." in ident or "\\" in ident:
        raise ValueError(f"bad id {ident!r}")
    return ident


def save_study(s: Study, data_dir: Path | None = None) -> Path:
    d = studies_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{_safe(s.id)}.json"
    path.write_text(s.model_dump_json())
    (d / f"{s.id}.summary.json").write_text(summarize(s).model_dump_json())
    return path


def load_study(ident: str, data_dir: Path | None = None) -> Study | None:
    path = studies_dir(data_dir) / f"{_safe(ident)}.json"
    return Study.model_validate_json(path.read_text()) if path.is_file() else None


def list_studies(data_dir: Path | None = None) -> list[StudySummary]:
    d = studies_dir(data_dir)
    if not d.is_dir():
        return []
    rows = [StudySummary.model_validate_json(p.read_text()) for p in d.glob("*.summary.json")]
    return sorted(rows, key=lambda r: r.created_at, reverse=True)
