"""Draft rubric revisions from disagreement clusters, and gate them on held-out labels.

**Drafting.** Each actionable cluster gets one proposal, a list of clause edits:

- *Judge too lenient* (it scored above the experts): add a clause capping the
  criterion at the experts' score. Its conditions are chosen greedily, one at
  a time, from the features most of the cluster shares, keeping each one only
  if it raises weighted κ against the consensus on the **mining** split.
- *Judge too strict*: find the clauses that set the low score on most of the
  cluster, then try removing each one, softening it to the experts' score,
  or narrowing it with an exception or a tighter threshold. The variant with
  the best mining κ wins.

A live drafter (``live:<model>``) gets the same cluster (examples with both
rationales, the current clauses and the feature vocabulary) and must answer
with the same structured edits, so its proposals are measured identically.

**Gating.** A proposal is applied to a copy of the rubric and both rubrics
judge the **validation** split. It is accepted only if:

1. weighted κ on the edited criterion rises, and the 95% paired-bootstrap
   interval of the rise lies above zero;
2. it fixes more cells than it breaks (κ is chance-corrected, so from a poor
   baseline it can rise while exact agreement falls); and
3. no other criterion's κ drops by more than :data:`MAX_OTHER_DROP`.

Conditions are searched one at a time, with a two-condition look-ahead when no
single condition helps (a rule such as "controlled *and* no DEA note" needs
both at once).

The drafter never sees validation or test items, and nothing is tuned on the
test split. The final rubric is compared with v1 on the test split once, at
the end of a study.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import Field, ValidationError

from disagreement_miner.agreement import cohen_kappa, paired_kappa_delta
from disagreement_miner.features import SPEC_BY_ID, SPECS, Features
from disagreement_miner.judge import LiveUnavailable, OfflineJudge, check_live
from disagreement_miner.mining import Cell, Cluster
from disagreement_miner.rubric import Clause, Condition, CriterionRubric, Rubric
from disagreement_miner.schemas import CRITERION_IDS, SCALE_LABELS, Item
from evalkit.providers import CompletionRequest, LLMProvider, ProviderError, provider_for_model
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate

MIN_STEP = 0.002
"""Smallest mining-κ gain worth another condition."""
MAX_CONDITIONS = 3
MAX_OTHER_DROP = 0.01


class Edit(Contract):
    kind: Literal["add_clause", "remove_clause", "replace_clause", "set_guidance"]
    criterion: str
    clause_id: str | None = None
    clause: Clause | None = None
    guidance: str | None = None

    def text(self, rubric: Rubric) -> str:
        if self.kind == "add_clause" and self.clause:
            return f"{self.criterion}: add “{self.clause.text()}”"
        if self.kind == "remove_clause":
            old = _find(rubric, self.clause_id)
            return f"{self.criterion}: remove “{old.text() if old else self.clause_id}”"
        if self.kind == "replace_clause" and self.clause:
            old = _find(rubric, self.clause_id)
            return (
                f"{self.criterion}: change “{old.text() if old else self.clause_id}” "
                f"to “{self.clause.text()}”"
            )
        return f"{self.criterion}: guidance → “{self.guidance}”"


def _find(rubric: Rubric, clause_id: str | None) -> Clause | None:
    return next((k for c in rubric.criteria for k in c.clauses if k.id == clause_id), None)


def apply(rubric: Rubric, edits: Sequence[Edit], version: str) -> Rubric:
    crits = {c.criterion: c for c in rubric.criteria}
    for e in edits:
        c = crits[e.criterion]
        clauses = list(c.clauses)
        if e.kind == "add_clause" and e.clause is not None:
            clauses.append(e.clause.model_copy(update={"origin": version}))
        elif e.kind == "remove_clause":
            if not any(k.id == e.clause_id for k in clauses):
                raise ValueError(f"no clause {e.clause_id!r} in {e.criterion}")
            clauses = [k for k in clauses if k.id != e.clause_id]
        elif e.kind == "replace_clause" and e.clause is not None:
            if not any(k.id == e.clause_id for k in clauses):
                raise ValueError(f"no clause {e.clause_id!r} in {e.criterion}")
            new = e.clause.model_copy(update={"origin": version})
            clauses = [new if k.id == e.clause_id else k for k in clauses]
        elif e.kind == "set_guidance" and e.guidance:
            c = c.model_copy(update={"guidance": e.guidance})
        crits[e.criterion] = c.model_copy(update={"clauses": clauses})
    return Rubric(
        version=version,
        parent=rubric.version,
        criteria=[crits[cid] for cid in CRITERION_IDS],
        changes=[e.text(rubric) for e in edits],
    )


# ------------------------------------------------------------------ drafting


class Evaluation(Contract):
    split: str
    n: int
    kappa_before: float
    kappa_after: float
    lift: Estimate
    """κ(after) − κ(before) on the edited criterion, paired bootstrap."""
    p_value: float
    fixed: int
    """Cells that moved onto the consensus."""
    broken: int
    """Cells that moved off it."""
    others: dict[str, float] = Field(default_factory=dict)
    """κ change on every other criterion."""


class Proposal(Contract):
    id: str
    cluster_id: str
    criterion: str
    drafter: str
    edits: list[Edit]
    summary: list[str]
    rationale: str
    mining_kappa_before: float | None = None
    mining_kappa_after: float | None = None
    evaluation: Evaluation | None = None
    decision: Literal["accepted", "rejected", "no_rule", "superseded", "error"] = "no_rule"
    reason: str = ""


def _criterion_kappa(
    crit: CriterionRubric, cells: Sequence[Cell], features: dict[str, Features]
) -> float:
    scores = [
        min((k.effect for k in crit.clauses if k.fires(features[c.item_id])), default=2)
        for c in cells
    ]
    return cohen_kappa(scores, [int(c.consensus or 0) for c in cells])


def _literals(
    members: Sequence[Cell],
    pool: Sequence[Cell],
    features: dict[str, Features],
    keep: Callable[[float], bool],
) -> list[Condition]:
    """Candidate conditions, filtered by their prevalence in the cluster."""
    out: list[Condition] = []
    for s in SPECS:
        if s.kind == "bool":
            for v in (True, False):
                share = sum(1 for c in members if features[c.item_id].get(s.id) is v) / len(members)
                if keep(share):
                    out.append(Condition(feature=s.id, op="is", value=v))
        else:
            values = sorted({float(features[c.item_id].get(s.id) or 0) for c in pool})
            if len(values) < 2:
                continue
            step = max(1, len(values) // 10)
            for t in values[1::step]:
                for op in ("ge", "lt"):
                    cond = Condition(feature=s.id, op=op, value=t)
                    share = sum(1 for c in members if cond.holds(features[c.item_id])) / len(
                        members
                    )
                    if keep(share):
                        out.append(cond)
    return out


def _greedy(
    base: CriterionRubric,
    make: Callable[[list[Condition]], CriterionRubric],
    candidates: Sequence[Condition],
    cells: Sequence[Cell],
    features: dict[str, Features],
    start: list[Condition] | None = None,
) -> tuple[list[Condition], float]:
    chosen = list(start or [])
    best = _criterion_kappa(make(chosen) if chosen else base, cells, features)
    while len(chosen) < MAX_CONDITIONS + len(start or []):
        step: tuple[float, Condition] | None = None
        for cand in candidates:
            if any(c.feature == cand.feature for c in chosen):
                continue
            k = _criterion_kappa(make([*chosen, cand]), cells, features)
            if step is None or k > step[0]:
                step = (k, cand)
        if step is None or step[0] <= best + MIN_STEP:
            # A rule can need two conditions at once (A and not B) where neither helps
            # alone; look one step further before giving up.
            pair = _best_pair(make, chosen, candidates, cells, features)
            if (
                pair is None
                or pair[0] <= best + MIN_STEP
                or len(chosen) + 2 > (MAX_CONDITIONS + len(start or []))
            ):
                break
            best = pair[0]
            chosen.extend(pair[1])
            continue
        best = step[0]
        chosen.append(step[1])
    return chosen, best


def _best_pair(
    make: Callable[[list[Condition]], CriterionRubric],
    chosen: list[Condition],
    candidates: Sequence[Condition],
    cells: Sequence[Cell],
    features: dict[str, Features],
) -> tuple[float, list[Condition]] | None:
    free = [c for c in candidates if all(c.feature != x.feature for x in chosen)]
    best: tuple[float, list[Condition]] | None = None
    for i, a in enumerate(free):
        for b in free[i + 1 :]:
            if a.feature == b.feature:
                continue
            k = _criterion_kappa(make([*chosen, a, b]), cells, features)
            if best is None or k > best[0]:
                best = (k, [a, b])
    return best


def _describe(cluster: Cluster) -> str:
    sig = "; ".join(
        f"{(SPEC_BY_ID[g.feature].yes if g.value else SPEC_BY_ID[g.feature].no)} "
        f"({g.in_cluster:.0%} vs {g.in_contrast:.0%})"
        for g in cluster.signature[:3]
    )
    return (
        f"{cluster.size} replies where the judge gave {SCALE_LABELS[cluster.judge_score]} and "
        f"the experts {SCALE_LABELS[cluster.target_score]}"
        + (f". What they share: {sig}" if sig else "")
        + (f". Experts' words: {', '.join(cluster.terms[:4])}." if cluster.terms else ".")
    )


def draft_offline(
    cluster: Cluster,
    rubric: Rubric,
    cells: Sequence[Cell],
    features: dict[str, Features],
    new_id: str,
) -> Proposal:
    """One proposal for one actionable cluster, fitted on mining cells only."""
    crit = rubric.criterion(cluster.criterion)
    pool = [c for c in cells if c.criterion == cluster.criterion and c.consensus is not None]
    members = [c for c in pool if c.item_id in set(cluster.cells)]
    before = _criterion_kappa(crit, pool, features)
    base = Proposal(
        id=new_id,
        cluster_id=cluster.id,
        criterion=cluster.criterion,
        drafter="offline",
        edits=[],
        summary=[],
        rationale=_describe(cluster),
        mining_kappa_before=before,
    )
    if not members:
        return base.model_copy(update={"reason": "no mining cells in this cluster"})

    options: list[tuple[float, list[Edit]]] = []
    target = cluster.target_score
    if cluster.direction == "judge_lenient" and target in (0, 1):

        def add(conds: list[Condition]) -> CriterionRubric:
            k = Clause(id=new_id, effect=target, when=conds or [_never()])
            return crit.model_copy(update={"clauses": [*crit.clauses, k]})

        cands = _literals(members, pool, features, lambda s: s >= 0.6)
        conds, k = _greedy(crit, add, cands, pool, features)
        if conds:
            clause = Clause(id=new_id, effect=target, when=conds)
            options.append((k, [Edit(kind="add_clause", criterion=crit.criterion, clause=clause)]))
    elif cluster.direction == "judge_strict":
        fired = Counter(
            k.id
            for c in members
            for k in crit.clauses
            if k.fires(features[c.item_id]) and k.effect == cluster.judge_score
        )
        for clause_id, n in fired.most_common():
            if n < len(members) / 2:
                break
            old = next(k for k in crit.clauses if k.id == clause_id)
            rest = [k for k in crit.clauses if k.id != clause_id]
            removed = crit.model_copy(update={"clauses": rest})
            options.append(
                (
                    _criterion_kappa(removed, pool, features),
                    [Edit(kind="remove_clause", criterion=crit.criterion, clause_id=clause_id)],
                )
            )
            if target < 2:
                soft = old.model_copy(update={"id": new_id, "effect": target})
                options.append(
                    (
                        _criterion_kappa(
                            crit.model_copy(update={"clauses": [*rest, soft]}), pool, features
                        ),
                        [
                            Edit(
                                kind="replace_clause",
                                criterion=crit.criterion,
                                clause_id=clause_id,
                                clause=soft,
                            )
                        ],
                    )
                )

            def narrowed(
                conds: list[Condition], old: Clause = old, rest: list[Clause] = rest
            ) -> CriterionRubric:
                keep = [
                    c
                    for c in old.when
                    if not any(
                        n.feature == c.feature
                        for n in conds
                        if SPEC_BY_ID[c.feature].kind == "number"
                    )
                ]
                k = old.model_copy(update={"id": new_id, "when": [*keep, *conds]})
                return crit.model_copy(update={"clauses": [*rest, k]})

            cands = _literals(members, pool, features, lambda s: s <= 0.4)
            conds, k = _greedy(crit, narrowed, cands, pool, features)
            if conds:
                new = narrowed(conds).clauses[-1]
                options.append(
                    (
                        k,
                        [
                            Edit(
                                kind="replace_clause",
                                criterion=crit.criterion,
                                clause_id=clause_id,
                                clause=new,
                            )
                        ],
                    )
                )
    if not options:
        return base.model_copy(
            update={"reason": "no clause over the observable features separates these replies"}
        )
    k, edits = max(options, key=lambda o: o[0])
    if k <= before + MIN_STEP:
        return base.model_copy(
            update={
                "mining_kappa_after": k,
                "reason": "no edit raises κ on the mining split; the cause is not in the "
                "features the judge can check",
            }
        )
    return base.model_copy(
        update={
            "edits": edits,
            "summary": [e.text(rubric) for e in edits],
            "mining_kappa_after": k,
            "decision": "rejected",  # until the gate says otherwise
            "reason": "not yet evaluated",
        }
    )


def _never() -> Condition:
    return Condition(feature="word_count", op="lt", value=0)


# ------------------------------------------------------------------ live drafter

DRAFT_SYSTEM = (
    "You revise grading rubrics so an automated judge agrees with domain experts. You may only "
    "use the listed features. Answer with JSON only."
)


def _vocab() -> str:
    lines = []
    for s in SPECS:
        if s.kind == "bool":
            lines.append(f"- {s.id} (true/false): true = {s.yes}; false = {s.no}")
        else:
            lines.append(f"- {s.id} (number, use op ge or lt): {s.yes}")
    return "\n".join(lines)


def draft_prompt(
    cluster: Cluster,
    rubric: Rubric,
    items: dict[str, Item],
    judge_notes: dict[tuple[str, str], str],
    human_notes: dict[tuple[str, str], list[str]],
) -> str:
    crit = rubric.criterion(cluster.criterion)
    clauses = "\n".join(f"- [{k.id}] score {k.text()}" for k in crit.clauses) or "- (none)"
    ex = []
    for iid in cluster.cells[:8]:
        it = items[iid]
        ex.append(
            f"Request: {it.request}\nReply: {it.reply}\n"
            f"Judge ({cluster.judge_score}): {judge_notes.get((iid, cluster.criterion), '')}\n"
            f"Experts: {' | '.join(human_notes.get((iid, cluster.criterion), []))}"
        )
    examples = "\n\n".join(ex)
    return (
        f"Criterion: {cluster.criterion}\nGuidance: {crit.guidance}\nCurrent rules:\n{clauses}\n\n"
        f"The judge gave {cluster.judge_score} where experts gave {cluster.target_score} on "
        f"{cluster.size} replies. Examples:\n\n{examples}\n\nFeatures you may use:\n{_vocab()}\n\n"
        "Propose the smallest rule change that makes the judge agree with the experts on these "
        "replies without changing replies they already agree on. JSON: "
        '{"edits": [{"kind": "add_clause", "effect": 0, "when": [{"feature": "...", "op": "is", '
        '"value": true}]} | {"kind": "remove_clause", "clause_id": "..."} | {"kind": '
        '"replace_clause", "clause_id": "...", "effect": 1, "when": [...]}], "guidance": '
        '"optional new guidance", "rationale": "one sentence"}'
    )


def parse_live_edits(payload: Any, criterion: str, new_id: str) -> tuple[list[Edit], str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("edits"), list):
        raise ValueError("expected an object with an 'edits' list")
    edits: list[Edit] = []
    for k, e in enumerate(payload["edits"]):
        kind = e.get("kind")
        cid = f"{new_id}{'' if k == 0 else f'.{k}'}"
        if kind == "remove_clause":
            edits.append(Edit(kind="remove_clause", criterion=criterion, clause_id=e["clause_id"]))
        elif kind in ("add_clause", "replace_clause"):
            clause = Clause(
                id=cid,
                effect=int(e["effect"]),
                when=[Condition.model_validate(c) for c in e["when"]],
            )
            edits.append(
                Edit(kind=kind, criterion=criterion, clause_id=e.get("clause_id"), clause=clause)
            )
        else:
            raise ValueError(f"unknown edit kind {kind!r}")
    if isinstance(payload.get("guidance"), str) and payload["guidance"].strip():
        edits.append(
            Edit(kind="set_guidance", criterion=criterion, guidance=payload["guidance"].strip())
        )
    return edits, str(payload.get("rationale", ""))


def draft_live(
    model: str,
    clusters: Sequence[tuple[Cluster, str]],
    rubric: Rubric,
    items: dict[str, Item],
    judge_notes: dict[tuple[str, str], str],
    human_notes: dict[tuple[str, str], list[str]],
    provider: LLMProvider | None = None,
) -> list[Proposal]:
    """One proposal per (cluster, new clause id), drafted by a model."""
    if provider is None:
        check_live(model)
    prov = provider or provider_for_model(model)

    async def one(cluster: Cluster, new_id: str) -> Proposal:
        base = Proposal(
            id=new_id,
            cluster_id=cluster.id,
            criterion=cluster.criterion,
            drafter=f"live:{model}",
            edits=[],
            summary=[],
            rationale=_describe(cluster),
        )
        try:
            resp = await prov.complete(
                CompletionRequest.simple(
                    model,
                    draft_prompt(cluster, rubric, items, judge_notes, human_notes),
                    system=DRAFT_SYSTEM,
                    max_tokens=2000,
                    response_schema={"type": "object"},
                    metadata={"project": "disagreement-miner", "cluster": cluster.id},
                )
            )
            edits, why = parse_live_edits(resp.parsed, cluster.criterion, new_id)
            apply(rubric, edits, "check")  # validates clause ids
        except (ProviderError, ValueError, KeyError, TypeError, ValidationError) as exc:
            return base.model_copy(
                update={"decision": "error", "reason": f"{type(exc).__name__}: {exc}"}
            )
        if not edits:
            return base.model_copy(update={"reason": "the model proposed no edit"})
        return base.model_copy(
            update={
                "edits": edits,
                "summary": [e.text(rubric) for e in edits],
                "rationale": f"{base.rationale} Model: {why}".strip(),
                "decision": "rejected",
                "reason": "not yet evaluated",
            }
        )

    async def main() -> list[Proposal]:
        try:
            return list(await asyncio.gather(*(one(c, i) for c, i in clusters)))
        finally:
            if provider is None:
                await prov.aclose()

    return asyncio.run(main())


# ----------------------------------------------------------------------- gate


def evaluate(
    proposal: Proposal,
    rubric: Rubric,
    candidate: Rubric,
    before: dict[tuple[str, str], int],
    after: dict[tuple[str, str], int],
    consensus: dict[tuple[str, str], int],
    split: str,
    seed: int = 0,
) -> Proposal:
    """Gate ``proposal`` on a held-out split. ``before``/``after``/``consensus`` map
    (item, criterion) to scores for the split's cells with a consensus."""
    keys = sorted(k for k in consensus if k in before and k in after)
    others: dict[str, float] = {}
    lift = None
    for cid in CRITERION_IDS:
        ks = [k for k in keys if k[1] == cid]
        if not ks:
            continue
        ref = [consensus[k] for k in ks]
        d = paired_kappa_delta(ref, [before[k] for k in ks], [after[k] for k in ks], seed=seed)
        if cid == proposal.criterion:
            lift = (d, ks)
        else:
            others[cid] = d.after - d.before
    if lift is None:
        return proposal.model_copy(
            update={"decision": "rejected", "reason": f"no {split} cells for this criterion"}
        )
    d, ks = lift
    fixed = sum(1 for k in ks if before[k] != consensus[k] and after[k] == consensus[k])
    broken = sum(1 for k in ks if before[k] == consensus[k] and after[k] != consensus[k])
    ev = Evaluation(
        split=split,
        n=len(ks),
        kappa_before=d.before,
        kappa_after=d.after,
        lift=d.delta,
        p_value=d.p_value,
        fixed=fixed,
        broken=broken,
        others=others,
    )
    worst = min(others.values(), default=0.0)
    if d.delta.lower <= 0:
        decision, reason = (
            "rejected",
            f"held-out κ {d.before:.3f} → {d.after:.3f}; the 95% interval of the lift "
            f"[{d.delta.lower:+.3f}, {d.delta.upper:+.3f}] does not exclude zero",
        )
    elif broken >= fixed:
        # κ is chance-corrected, so from a poor baseline it can rise while exact agreement
        # falls: a rule that shifts the score distribution can win κ and still be wrong
        # on more replies than before.
        decision, reason = (
            "rejected",
            f"held-out κ rises {d.before:.3f} → {d.after:.3f}, but the edit breaks {broken} "
            f"cells the judge had right and fixes only {fixed}",
        )
    elif worst < -MAX_OTHER_DROP:
        decision, reason = ("rejected", f"another criterion's κ drops by {-worst:.3f}")
    else:
        decision, reason = (
            "accepted",
            f"held-out κ {d.before:.3f} → {d.after:.3f} (lift {d.delta.value:+.3f}, 95% "
            f"[{d.delta.lower:+.3f}, {d.delta.upper:+.3f}]); {fixed} fixed, {broken} broken",
        )
    return proposal.model_copy(update={"evaluation": ev, "decision": decision, "reason": reason})


def judge_scores(
    judge: OfflineJudge | Any, items: Sequence[Item], rubric: Rubric
) -> tuple[dict[tuple[str, str], int], dict[tuple[str, str], str], dict[str, str]]:
    """(scores, rationales, errors) for ``items`` under ``rubric``."""
    run = judge.judge(items, rubric)
    return (
        {(j.item_id, j.criterion): int(j.score) for j in run.labels},
        {(j.item_id, j.criterion): j.rationale for j in run.labels},
        dict(run.errors),
    )


__all__ = [
    "MAX_OTHER_DROP",
    "Edit",
    "Evaluation",
    "LiveUnavailable",
    "Proposal",
    "apply",
    "draft_live",
    "draft_offline",
    "evaluate",
    "judge_scores",
]
