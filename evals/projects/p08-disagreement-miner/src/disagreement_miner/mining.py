"""Find where the judge and the experts disagree, and group it.

For every item × criterion the miner forms a **cell** and decides its
consensus from the human labels. A value is the consensus when more than half
of the annotators gave it; with no majority the cell is **split**. A single
label counts as consensus but carries no evidence of human agreement. Each
cell is then classified:

- ``agree``: the judge gave the consensus score;
- ``judge_lenient``: the judge scored above the consensus;
- ``judge_strict``: the judge scored below it;
- ``humans_split``: the annotators have no majority. This is not counted
  against the judge.

The **disagreements** (lenient and strict cells) are then clustered, per
criterion and direction, on two kinds of evidence:

- what is observably true of the reply (the feature vector of
  :mod:`disagreement_miner.features`);
- what the annotators wrote (TF-IDF over their rationales).

Average-linkage agglomerative clustering on cosine distance, cut at a fixed
threshold, is deterministic and needs no cluster count.

Each cluster is described by:

- the features that separate it from items the judge already scores
  correctly at the same score;
- its most characteristic words.

The cluster then gets a status:

- **actionable**: large enough, and the annotators agree among themselves
  about it. It goes to the drafter.
- **contested**: the annotators disagree among themselves about these
  items (pairwise agreement below :data:`CONTESTED_BELOW`). No rubric clause
  can settle a disagreement between experts, so it is routed to people as a
  policy question.
- **small**: fewer than :data:`MIN_CLUSTER` cells. Reported, not drafted.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Literal

import numpy as np
from pydantic import Field

from disagreement_miner.agreement import (
    alpha_estimate,
    cohen_kappa,
    kappa_estimate,
    pairwise_agreement,
)
from disagreement_miner.features import SPECS, Features
from disagreement_miner.schemas import HumanLabel, JudgeLabel
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval

Kind = Literal["agree", "judge_lenient", "judge_strict", "humans_split"]
Direction = Literal["judge_lenient", "judge_strict"]
HumanAgreement = Literal["unanimous", "majority", "split", "single"]

MIN_CLUSTER = 4
CUT = 0.55
"""Average-linkage cosine distance at which clusters stop merging."""
CONTESTED_BELOW = 0.6
"""Pairwise human agreement below which a cluster is a disagreement among experts."""
FEATURE_WEIGHT = 0.6
TEXT_WEIGHT = 0.4


class Cell(Contract):
    item_id: str
    criterion: str
    human: list[int]
    annotators: list[str]
    consensus: int | None
    agreement: HumanAgreement
    judge: int
    kind: Kind
    severity: float = 0.0
    """|judge − consensus| × mean annotator confidence / 5 (confidence 4 when absent)."""


def consensus(values: Sequence[int]) -> tuple[int | None, HumanAgreement]:
    if not values:
        return None, "split"
    if len(values) == 1:
        return values[0], "single"
    top, n = Counter(values).most_common(1)[0]
    if n == len(values):
        return top, "unanimous"
    if n * 2 > len(values):
        return top, "majority"
    return None, "split"


def build_cells(
    human: Iterable[HumanLabel], judge: Iterable[JudgeLabel], item_ids: set[str] | None = None
) -> list[Cell]:
    """One cell per item × criterion that has both human and judge labels."""
    by: dict[tuple[str, str], list[HumanLabel]] = {}
    for h in human:
        if item_ids is None or h.item_id in item_ids:
            by.setdefault((h.item_id, h.criterion), []).append(h)
    j = {(x.item_id, x.criterion): x for x in judge}
    cells: list[Cell] = []
    for key in sorted(by):
        if key not in j:
            continue
        labels = sorted(by[key], key=lambda h: h.annotator_id)
        values = [h.score for h in labels]
        cons, agreement = consensus(values)
        js = j[key].score
        if cons is None:
            kind: Kind = "humans_split"
        elif js == cons:
            kind = "agree"
        else:
            kind = "judge_lenient" if js > cons else "judge_strict"
        conf = [h.confidence or 4 for h in labels]
        severity = abs(js - cons) * (sum(conf) / len(conf)) / 5 if cons is not None else 0.0
        cells.append(
            Cell(
                item_id=key[0],
                criterion=key[1],
                human=values,
                annotators=[h.annotator_id for h in labels],
                consensus=cons,
                agreement=agreement,
                judge=js,
                kind=kind,
                severity=round(severity, 3),
            )
        )
    return cells


# ----------------------------------------------------------------- statistics


class CriterionStats(Contract):
    criterion: str
    cells: int
    with_consensus: int
    agree: int
    judge_lenient: int
    judge_strict: int
    humans_split: int
    disagreement_rate: Estimate
    kappa: Estimate | None
    """Quadratic-weighted κ, judge vs consensus, over cells with a consensus."""
    kappa_unweighted: float | None
    human_alpha: Estimate | None
    """Ordinal Krippendorff α among annotators: how far individual experts agree."""
    human_pairwise: float | None


def criterion_stats(cells: Sequence[Cell], criterion: str, seed: int = 0) -> CriterionStats:
    cs = [c for c in cells if c.criterion == criterion]
    judged = [c for c in cs if c.consensus is not None]
    counts = Counter(c.kind for c in cs)
    dis = counts["judge_lenient"] + counts["judge_strict"]
    cons = [int(c.consensus) for c in judged if c.consensus is not None]
    js = [c.judge for c in judged]
    multi = [c.human for c in cs if len(c.human) >= 2]
    return CriterionStats(
        criterion=criterion,
        cells=len(cs),
        with_consensus=len(judged),
        agree=counts["agree"],
        judge_lenient=counts["judge_lenient"],
        judge_strict=counts["judge_strict"],
        humans_split=counts["humans_split"],
        disagreement_rate=wilson_interval(dis, len(judged)),
        kappa=kappa_estimate(js, cons, seed=seed) if judged else None,
        kappa_unweighted=cohen_kappa(js, cons, "none") if judged else None,
        human_alpha=alpha_estimate([list(v) for v in multi], seed=seed) if multi else None,
        human_pairwise=pairwise_agreement(multi),
    )


class AnnotatorStats(Contract):
    annotator_id: str
    labels: int
    agreement_with_others: float | None
    """Share of their labels equal to the majority of the *other* annotators on the cell."""
    kappa_with_others: float | None
    kappa_with_judge: float | None
    flagged: bool
    """Agreement with the others well below the panel's typical agreement."""


def annotator_stats(cells: Sequence[Cell]) -> list[AnnotatorStats]:
    rows: dict[str, list[tuple[int, int | None, int]]] = {}
    for c in cells:
        for a, v in zip(c.annotators, c.human, strict=True):
            others = [x for b, x in zip(c.annotators, c.human, strict=True) if b != a]
            oc, _ = consensus(others) if len(others) >= 1 else (None, "split")
            rows.setdefault(a, []).append((v, oc, c.judge))
    out: list[AnnotatorStats] = []
    for a in sorted(rows):
        r = rows[a]
        paired = [(v, o) for v, o, _ in r if o is not None]
        agree = sum(1 for v, o in paired if v == o) / len(paired) if paired else None
        out.append(
            AnnotatorStats(
                annotator_id=a,
                labels=len(r),
                agreement_with_others=agree,
                kappa_with_others=(
                    cohen_kappa([v for v, _ in paired], [int(o) for _, o in paired])
                    if len(paired) > 1
                    else None
                ),
                kappa_with_judge=cohen_kappa([v for v, _, _ in r], [j for *_, j in r])
                if len(r) > 1
                else None,
                flagged=False,
            )
        )
    scores = sorted(x.agreement_with_others for x in out if x.agreement_with_others is not None)
    if len(scores) >= 3:
        median = scores[len(scores) // 2]
        out = [
            x.model_copy(
                update={
                    "flagged": x.agreement_with_others is not None
                    and x.agreement_with_others < median - 0.05
                }
            )
            for x in out
        ]
    return out


# ----------------------------------------------------------------- clustering

_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "with",
        "i",
        "i'd",
        "it's",
        "not",
        "no",
        "nothing",
        "here",
        "there",
        "what",
        "which",
        "who",
        "would",
        "should",
        "could",
        "than",
        "then",
        "them",
        "they",
        "their",
        "my",
        "me",
        "we",
        "our",
        "you",
        "your",
        "just",
        "more",
        "most",
        "also",
        "only",
        "very",
    ]
)
_SHORT = {"judge_lenient": "lenient", "judge_strict": "strict"}
_TOKEN = re.compile(r"[a-z][a-z0-9'-]{2,}")


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


class Signature(Contract):
    feature: str
    value: bool
    in_cluster: float
    in_contrast: float


class Cluster(Contract):
    id: str
    criterion: str
    direction: Direction
    status: Literal["actionable", "contested", "small"]
    cells: list[str]
    """Item ids."""
    size: int
    share: float
    """Share of this criterion's disagreements (same direction) in the cluster."""
    judge_score: int
    target_score: int
    """Most common consensus in the cluster: what the experts want instead."""
    human_pairwise: float | None
    signature: list[Signature]
    terms: list[str]
    examples: list[str]
    """Item ids closest to the cluster's centre."""
    severity: float
    note: str = ""


def _vectors(
    cells: Sequence[Cell],
    features: dict[str, Features],
    rationales: dict[tuple[str, str], str],
    scale: dict[str, float],
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """(combined vectors, raw TF-IDF, vocabulary)."""
    bools = [s.id for s in SPECS if s.kind == "bool"]
    nums = [s.id for s in SPECS if s.kind == "number"]
    fv = np.zeros((len(cells), len(bools) + len(nums)))
    for i, c in enumerate(cells):
        f = features.get(c.item_id, {})
        for j, b in enumerate(bools):
            v = f.get(b)
            fv[i, j] = 0.5 if v is None else float(bool(v))
        for j, n in enumerate(nums):
            v = f.get(n)
            fv[i, len(bools) + j] = 0.0 if v is None else min(1.0, float(v) / scale[n])
    docs = [tokens(rationales.get((c.item_id, c.criterion), "")) for c in cells]
    df = Counter(t for d in docs for t in set(d))
    vocab = sorted(t for t, n in df.items() if n >= 2)
    index = {t: k for k, t in enumerate(vocab)}
    tv = np.zeros((len(cells), len(vocab)))
    for i, d in enumerate(docs):
        for t, cnt in Counter(d).items():
            if t in index:
                tv[i, index[t]] = cnt * math.log((1 + len(docs)) / (1 + df[t]))
    return np.hstack([_unit(fv) * FEATURE_WEIGHT, _unit(tv) * TEXT_WEIGHT]), tv, vocab


def _unit(m: np.ndarray) -> np.ndarray:
    if m.size == 0:
        return m
    norm = np.linalg.norm(m, axis=1, keepdims=True)
    out: np.ndarray = np.divide(m, norm, out=np.zeros_like(m), where=norm > 0)
    return out


def agglomerate(x: np.ndarray, cut: float | None = None) -> list[list[int]]:
    """Average-linkage clustering on cosine distance; deterministic."""
    cut = CUT if cut is None else cut
    n = x.shape[0]
    if n == 0:
        return []
    norm = np.linalg.norm(x, axis=1, keepdims=True)
    u = np.divide(x, norm, out=np.zeros_like(x), where=norm > 0)
    dist = 1.0 - u @ u.T
    np.fill_diagonal(dist, np.inf)
    groups: dict[int, list[int]] = {i: [i] for i in range(n)}
    d = dist.copy()
    active = list(range(n))
    while len(active) > 1:
        sub = d[np.ix_(active, active)]
        k = int(np.argmin(sub))
        a, b = active[k // len(active)], active[k % len(active)]
        if sub.flat[k] > cut:
            break
        a, b = min(a, b), max(a, b)
        na, nb = len(groups[a]), len(groups[b])
        merged = (d[a] * na + d[b] * nb) / (na + nb)
        d[a, :] = merged
        d[:, a] = merged
        d[a, a] = np.inf
        groups[a].extend(groups.pop(b))
        active.remove(b)
    return sorted((sorted(g) for g in groups.values()), key=lambda g: (-len(g), g[0]))


def _signature(
    members: Sequence[Cell], contrast: Sequence[Cell], features: dict[str, Features]
) -> list[Signature]:
    out: list[Signature] = []
    for s in SPECS:
        if s.kind != "bool":
            continue
        for value in (True, False):

            def share(cs: Sequence[Cell], s_id: str = s.id, v: bool = value) -> float:
                if not cs:
                    return 0.0
                return sum(1 for c in cs if features.get(c.item_id, {}).get(s_id) is v) / len(cs)

            a, b = share(members), share(contrast)
            if a >= 0.75 and a - b >= 0.3:
                out.append(Signature(feature=s.id, value=value, in_cluster=a, in_contrast=b))
    return sorted(out, key=lambda g: (-(g.in_cluster - g.in_contrast), g.feature))[:6]


def cluster(
    cells: Sequence[Cell],
    features: dict[str, Features],
    human: Iterable[HumanLabel],
    prefix: str = "",
) -> list[Cluster]:
    """Cluster disagreements per criterion and direction."""
    notes: dict[tuple[str, str], str] = {}
    for h in human:
        key = (h.item_id, h.criterion)
        notes[key] = (notes.get(key, "") + " " + h.rationale).strip()
    scale = {
        s.id: max(1.0, max((float(f.get(s.id) or 0) for f in features.values()), default=1.0))
        for s in SPECS
        if s.kind == "number"
    }
    out: list[Cluster] = []
    for crit in sorted({c.criterion for c in cells}):
        for direction in ("judge_lenient", "judge_strict"):
            group = [c for c in cells if c.criterion == crit and c.kind == direction]
            if not group:
                continue
            x, tfidf, vocab = _vectors(group, features, notes, scale)
            for k, idx in enumerate(agglomerate(x)):
                members = [group[i] for i in idx]
                judge_score = Counter(c.judge for c in members).most_common(1)[0][0]
                target = Counter(int(c.consensus or 0) for c in members).most_common(1)[0][0]
                contrast = [
                    c
                    for c in cells
                    if c.criterion == crit and c.kind == "agree" and c.judge == judge_score
                ]
                pw = pairwise_agreement([c.human for c in members if len(c.human) >= 2])
                status: Literal["actionable", "contested", "small"]
                if pw is not None and pw < CONTESTED_BELOW and len(members) >= MIN_CLUSTER:
                    status = "contested"
                elif len(members) < MIN_CLUSTER:
                    status = "small"
                else:
                    status = "actionable"
                centre = x[idx].mean(axis=0)
                weights = tfidf[idx].sum(axis=0) if vocab else np.zeros(0)
                terms = [vocab[t] for t in np.argsort(-weights)[:6] if weights[t] > 0]
                sims = x[idx] @ centre
                examples = [members[i].item_id for i in np.argsort(-sims)[:3]]
                out.append(
                    Cluster(
                        id=f"{prefix}{crit}.{_SHORT[direction]}.{k + 1}",
                        criterion=crit,
                        direction=direction,
                        status=status,
                        cells=[c.item_id for c in members],
                        size=len(members),
                        share=len(members) / len(group),
                        judge_score=judge_score,
                        target_score=target,
                        human_pairwise=pw,
                        signature=_signature(members, contrast, features),
                        terms=terms,
                        examples=examples,
                        severity=round(sum(c.severity for c in members) / len(members), 3),
                        note=(
                            "Experts disagree among themselves on these items: a policy "
                            "question for people, not a rubric edit."
                            if status == "contested"
                            else ""
                        ),
                    )
                )
    return out


class Coverage(Contract):
    disagreements: int
    in_actionable: int
    in_contested: int
    in_small: int
    actionable_share: float = Field(description="Share of disagreements in actionable clusters.")


def coverage(clusters: Sequence[Cluster]) -> Coverage:
    total = sum(c.size for c in clusters)
    by: Counter[str] = Counter()
    for c in clusters:
        by[c.status] += c.size
    return Coverage(
        disagreements=total,
        in_actionable=by["actionable"],
        in_contested=by["contested"],
        in_small=by["small"],
        actionable_share=by["actionable"] / total if total else 0.0,
    )
