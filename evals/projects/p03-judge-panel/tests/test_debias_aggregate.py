from __future__ import annotations

import numpy as np
import pytest

from disagreement_miner.agreement import cohen_kappa
from judge_panel.aggregate import (
    JudgeModel,
    build_cells,
    compare_with_experts,
    kappa_counts,
    queue_stats,
    review_queue,
)
from judge_panel.debias import (
    excluded,
    excluded_from_pair,
    item_residuals,
    peer_baseline,
    position_report,
    probe_preferences,
    self_preference_report,
    slope_estimate,
    swap_verdict,
)
from judge_panel.reference import ReferenceSet
from judge_panel.schemas import JudgeSpec, PairLabel, PointLabel


def _pl(order: str, winner: str, pair: str = "p") -> PairLabel:
    return PairLabel(judge="j", pair_id=pair, order=order, winner=winner, confidence=0.7)  # type: ignore[arg-type]


class TestSwap:
    @pytest.mark.parametrize(
        ("ab", "ba", "verdict", "consistent"),
        [
            ("first", "second", "A", True),  # A both times
            ("second", "first", "B", True),  # B both times
            ("tie", "tie", "tie", True),
            ("first", "first", "tie", False),  # always the first slot: order decided it
            ("second", "second", "tie", False),
            ("first", "tie", "tie", False),
        ],
    )
    def test_table(self, ab: str, ba: str, verdict: str, consistent: bool) -> None:
        assert swap_verdict(_pl("AB", ab), _pl("BA", ba)) == (verdict, consistent)

    def test_missing_order_gives_no_verdict(self) -> None:
        assert swap_verdict(_pl("AB", "first"), None) == (None, False)

    def test_preferred_maps_slots_back(self) -> None:
        assert _pl("AB", "first").preferred == "A"
        assert _pl("BA", "first").preferred == "B"
        assert _pl("BA", "second").preferred == "A"


class TestPosition:
    def test_order_driven_judge(self, small_ref: ReferenceSet) -> None:
        pairs = small_ref.pairs
        by = {}
        for p in pairs:
            by[(p.id, "AB")] = _pl("AB", "first", p.id)
            by[(p.id, "BA")] = _pl("BA", "first", p.id)
        rep = position_report("j", pairs, by, small_ref)
        assert rep.pairs == rep.inconsistent == len(pairs)
        assert rep.first_slot_share == 1.0
        assert rep.first_chosen is not None
        assert rep.first_chosen.value == 1.0

    def test_order_blind_judge(self, small_ref: ReferenceSet) -> None:
        pairs = small_ref.pairs
        by = {}
        for p in pairs:
            by[(p.id, "AB")] = _pl("AB", "first", p.id)
            by[(p.id, "BA")] = _pl("BA", "second", p.id)
        rep = position_report("j", pairs, by, small_ref)
        assert rep.inconsistent == 0
        assert rep.first_slot_share is None
        assert rep.first_chosen is not None
        assert rep.first_chosen.value == 0.5


def test_slope_estimate_recovers_a_planted_slope() -> None:
    gen = np.random.default_rng(0)
    x = gen.uniform(2, 5, 400)
    y = 0.4 * x + gen.normal(0, 0.2, 400)
    est = slope_estimate([f"i{k // 2}" for k in range(400)], x.tolist(), y.tolist())
    assert est is not None
    assert est.lower < 0.4 < est.upper
    assert slope_estimate(["a"] * 5, [1.0] * 5, [1.0] * 5) is None


def test_probe_preferences(small_ref: ReferenceSet) -> None:
    probes = [p for p in small_ref.pairs if p.kind == "verbosity"]
    longer = {
        p.id: "A" if small_ref.by_id[p.a].words > small_ref.by_id[p.b].words else "B"
        for p in probes
    }
    n, padded, concise = probe_preferences(probes, longer, small_ref)  # type: ignore[arg-type]
    assert (n, padded, concise) == (len(probes), len(probes), 0)


class TestSelfPreference:
    def _labels(self, ref: ReferenceSet, judge: str, bonus_family: str | None) -> list[PointLabel]:
        out = []
        for r in ref.items:
            for cid in ref.criteria:
                hm = ref.human_mean(r.id, cid) or 0.0
                v = hm + (0.8 if bonus_family and r.author == bonus_family else 0.0)
                out.append(
                    PointLabel(
                        judge=judge,
                        item_id=r.id,
                        criterion=cid,
                        score=int(min(2, max(0, round(v)))),
                        confidence=0.8,
                    )
                )
        return out

    def test_flags_only_the_planted_judge(self, ref: ReferenceSet) -> None:
        labels = {
            "a": self._labels(ref, "a", "A"),
            "b": self._labels(ref, "b", None),
            "c": self._labels(ref, "c", None),
        }
        fam = {"a": "A", "b": "B", "c": "C"}
        res = {j: item_residuals(labs, ref) for j, labs in labels.items()}
        reports = {
            j: self_preference_report(
                j, fam[j], labels[j], ref, baseline=peer_baseline(j, res, fam, ref)
            )
            for j in labels
        }
        assert reports["a"].flagged
        assert not reports["b"].flagged
        assert not reports["c"].flagged

    def test_too_few_items(self, ref: ReferenceSet) -> None:
        r = self_preference_report("a", "Z", [], ref)
        assert r.delta is None
        assert not r.flagged

    def test_exclusion(self, ref: ReferenceSet) -> None:
        a = next(r for r in ref.items if r.author == "A")
        b = next(r for r in ref.items if r.author == "B")
        assert excluded("A", a)
        assert not excluded("A", a, active=False)
        assert excluded_from_pair("A", a, b)
        assert not excluded_from_pair("A", a, a)


class TestKappa:
    def test_matches_project_08(self) -> None:
        gen = np.random.default_rng(2)
        a = gen.integers(0, 3, 300)
        b = np.where(gen.random(300) < 0.7, a, gen.integers(0, 3, 300))
        cm = np.zeros((3, 3))
        for x, y in zip(a, b, strict=True):
            cm[x, y] += 1
        assert float(kappa_counts(cm)) == pytest.approx(
            cohen_kappa(a.tolist(), b.tolist(), weights="quadratic")
        )

    def test_stacked_and_degenerate(self) -> None:
        eye = np.eye(3) * 10
        out = kappa_counts(np.stack([eye, eye]))
        assert out.shape == (2,)
        assert np.allclose(out, 1.0)
        assert np.isnan(kappa_counts(np.zeros((3, 3)).astype(float) + np.diag([5, 0, 0])))


class TestCells:
    def _setup(self, ref: ReferenceSet) -> tuple[list[JudgeSpec], dict[str, list[PointLabel]]]:
        specs = [
            JudgeSpec(id=f"j{k}", model="simulated:alpha", family=f, label=f"J{k}")
            for k, f in enumerate("ABC")
        ]
        labels: dict[str, list[PointLabel]] = {s.id: [] for s in specs}
        for i, r in enumerate(ref.items):
            for cid in ref.criteria:
                for k, s in enumerate(specs):
                    score = 2 if (k == 0 and i % 5 == 0) else 0
                    labels[s.id].append(
                        PointLabel(
                            judge=s.id, item_id=r.id, criterion=cid, score=score, confidence=0.9
                        )
                    )
        return specs, labels

    def test_spread_and_exclusion_flags(self, small_ref: ReferenceSet) -> None:
        specs, labels = self._setup(small_ref)
        models = {s.id: JudgeModel(judge=s.id, family=s.family, mean_log_words=4.0) for s in specs}
        cells = build_cells(small_ref, specs, labels, models, excluding={"j0", "j1", "j2"})
        for c in cells:
            author = small_ref.by_id[c.item_id].author
            assert len(c.included) == 2
            assert all(models[j].family != author for j in c.included)
            assert "fewer_than_two_judges" not in c.flags
        disagree = [c for c in cells if "judges_disagree" in c.flags]
        assert disagree
        assert all(c.spread == 2.0 and "j0" in c.included for c in disagree)
        queue = review_queue(cells)
        assert {e.item_id for e in queue} == {c.item_id for c in disagree}
        stats = queue_stats(cells, 1.0)
        assert stats.queued_cells == len(disagree)

    def test_single_judge_is_flagged(self, small_ref: ReferenceSet) -> None:
        specs, labels = self._setup(small_ref)
        one = specs[:1]
        models = {"j0": JudgeModel(judge="j0", family="A", mean_log_words=4.0)}
        cells = build_cells(small_ref, one, {"j0": labels["j0"]}, models)
        assert all("fewer_than_two_judges" in c.flags for c in cells)
        assert all(c.spread is None for c in cells)


class TestExpertComparison:
    def test_consensus_predictor_beats_experts(self, ref: ReferenceSet) -> None:
        test = {r.id for r in ref.split_items("test")}
        pred = {}
        for r in ref.items:
            for cid in ref.criteria:
                c = ref.consensus(r.id, cid)
                if c is not None:
                    pred[(r.id, cid)] = c
        k = compare_with_experts(ref, pred, test, resamples=200)
        assert k is not None
        assert k.panel_vs_experts.value > k.experts_vs_experts.value
        assert k.difference.lower > 0

    def test_constant_predictor_is_worse(self, ref: ReferenceSet) -> None:
        test = {r.id for r in ref.split_items("test")}
        pred = {(r.id, cid): 2 for r in ref.items for cid in ref.criteria}
        k = compare_with_experts(ref, pred, test, resamples=200)
        assert k is not None
        assert k.difference.upper < 0

    def test_empty(self, ref: ReferenceSet) -> None:
        assert compare_with_experts(ref, {}, set()) is None

    def test_interval_does_not_depend_on_item_order(self, ref: ReferenceSet) -> None:
        # Items arrive as a set, whose order changes with the process's hash seed;
        # the bootstrap must resample the same list whatever that order is.
        ids = [r.id for r in ref.split_items("test")]
        pred = {(r.id, cid): 1 for r in ref.items for cid in ref.criteria}
        forward = compare_with_experts(ref, pred, ids, resamples=200)
        backward = compare_with_experts(ref, pred, list(reversed(ids)), resamples=200)
        assert forward is not None
        assert backward is not None
        assert forward.difference == backward.difference
