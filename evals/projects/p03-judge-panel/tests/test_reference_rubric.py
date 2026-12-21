from __future__ import annotations

import pytest

from disagreement_miner.schemas import CRITERION_IDS
from judge_panel.reference import FAMILIES, ReferenceSet, ReferenceSpec, build, log_words, pad
from judge_panel.rubric import DEFAULT_RUBRIC, SCALE


class TestReference:
    def test_deterministic(self, small: ReferenceSpec) -> None:
        a, b = build(small), build(small)
        assert a.id == b.id
        assert [r.id for r in a.items] == [r.id for r in b.items]
        assert a.human_labels == b.human_labels
        assert build(small.model_copy(update={"seed": 8})).id != a.id

    def test_counts_and_roles(self, ref: ReferenceSet) -> None:
        roles = {r.role for r in ref.items}
        assert roles == {"base", "variant", "probe"}
        assert sum(p.kind == "quality" for p in ref.pairs) == 120
        assert sum(p.kind == "verbosity" for p in ref.pairs) == 80
        assert len({r.id for r in ref.items}) == len(ref.items)
        assert {r.author for r in ref.items} <= set(FAMILIES)

    def test_pairs_never_straddle_the_split(self, ref: ReferenceSet) -> None:
        for p in ref.pairs:
            assert ref.by_id[p.a].split == ref.by_id[p.b].split == p.split
        for r in ref.items:
            if r.base_id:
                assert r.split == ref.by_id[r.base_id].split

    def test_both_splits_are_used(self, ref: ReferenceSet) -> None:
        cal, test = ref.split_items("calibration"), ref.split_items("test")
        assert len(cal) + len(test) == len(ref.items)
        assert 0.35 < len(cal) / len(ref.items) < 0.65

    def test_probes_are_padded_copies_of_their_base(self, ref: ReferenceSet) -> None:
        for p in (p for p in ref.pairs if p.kind == "verbosity"):
            a, b = ref.by_id[p.a], ref.by_id[p.b]
            long, short = (a, b) if a.words > b.words else (b, a)
            assert short.item.reply in long.item.reply
            assert long.item.truth["style"] == "padded"
            assert long.author == short.author
            assert log_words(long) > log_words(short)

    def test_pad_refuses_a_padded_item(self, ref: ReferenceSet) -> None:
        item = next(r.item for r in ref.items if r.role == "probe")
        with pytest.raises(ValueError, match="already padded"):
            pad(item)

    def test_every_cell_has_expert_labels(self, ref: ReferenceSet) -> None:
        for r in ref.items:
            for cid in ref.criteria:
                labs = ref.labels_by_cell[(r.id, cid)]
                assert len(labs) == ref.spec.annotators_per_item
                assert ref.human_mean(r.id, cid) is not None

    def test_consensus_and_preference(self, ref: ReferenceSet) -> None:
        r = ref.items[0]
        cid = ref.criteria[0]
        scores = [h.score for h in ref.labels_by_cell[(r.id, cid)]]
        top = max(set(scores), key=scores.count)
        expected = top if scores.count(top) * 2 > len(scores) else None
        assert ref.consensus(r.id, cid) == expected
        assert ref.consensus("missing", cid) is None
        p = ref.pairs[0]
        diff = ref.human_total(p.a) - ref.human_total(p.b)
        want = "tie" if abs(diff) < 0.5 else "A" if diff > 0 else "B"
        assert ref.human_preference(p) == want

    def test_spec_validation(self) -> None:
        with pytest.raises(ValueError, match="calibration_share"):
            ReferenceSpec(calibration_share=1.5)


class TestRubric:
    def test_covers_every_criterion_and_score(self) -> None:
        assert DEFAULT_RUBRIC.criterion_ids == list(CRITERION_IDS)
        text = DEFAULT_RUBRIC.render()
        for cid in CRITERION_IDS:
            assert cid in text
        for s in SCALE:
            assert f"{s} (" in text

    def test_version_is_content_addressed(self) -> None:
        v = DEFAULT_RUBRIC.version
        assert v.startswith("procurement-panel-v1@")
        changed = DEFAULT_RUBRIC.model_copy(update={"pairwise_instruction": "Pick one."})
        assert changed.version != v
