"""Synthetic panel, ingestion (native, CSV, Label Studio, judge JSONL) and storage."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from disagreement_miner import labels as store
from disagreement_miner.annotators import PANEL, expert_view
from disagreement_miner.schemas import CRITERION_IDS, LabelSet
from disagreement_miner.selftest import ingestion_roundtrip

from .conftest import labelset


def test_synthetic_shape() -> None:
    ls = labelset()
    assert len(ls.items) == 600
    per_cell = Counter((h.item_id, h.criterion) for h in ls.human_labels)
    assert set(per_cell.values()) == {3}
    assert len(per_cell) == 600 * len(CRITERION_IDS)
    assert set(ls.annotators) == {p.id for p in PANEL}
    load = Counter(h.annotator_id for h in ls.human_labels)
    assert max(load.values()) - min(load.values()) <= len(CRITERION_IDS) * 2  # balanced
    assert ls.id == store.synthetic(600, 7, 3).id


def test_careful_annotators_mostly_match_expert_view() -> None:
    ls = labelset()
    items = {i.id: i for i in ls.items}
    agree = Counter()
    total = Counter()
    for h in ls.human_labels:
        want, why = expert_view(items[h.item_id])[h.criterion]
        if why == "contested":
            continue
        total[h.annotator_id] += 1
        agree[h.annotator_id] += int(h.score == want)
    rates = {a: agree[a] / total[a] for a in total}
    assert rates["ann_comp"] > 0.95
    assert rates["ann_new"] < rates["ann_comp"] - 0.05


def test_labelset_validator_rejects_unknown_items() -> None:
    ls = labelset()
    bad = ls.model_dump()
    bad["items"] = bad["items"][:10]
    with pytest.raises(ValidationError):
        LabelSet.model_validate(bad)


def test_roundtrip_all_formats() -> None:
    ok, detail = ingestion_roundtrip(labelset())
    assert ok, detail


def test_score_words() -> None:
    assert store.score_of("Meets") == 2
    assert store.score_of(" partial ") == 1
    assert store.score_of(0) == 0
    assert store.score_of("2") == 2
    for bad in (3, -1, "great", True, 1.5):
        with pytest.raises(ValueError, match="score"):
            store.score_of(bad)


def test_csv_ingest_reports_bad_rows() -> None:
    items = "id,request,reply\na,Need gloves,I recommend McKesson.\n,missing id,x\n"
    labels = (
        "item_id,annotator_id,criterion,score,confidence,rationale\n"
        "a,ann1,correctness,meets,5,fine\n"
        "a,ann2,correctness,7,,out of range\n"
        "a,ann2,tone,1,,unknown criterion\n"
        "zzz,ann1,correctness,1,,unknown item\n"
    )
    ls, rep = store.from_csv(items, labels, "upload")
    assert [i.id for i in ls.items] == ["a"]
    assert len(ls.human_labels) == 1
    assert len(rep.skipped) >= 3
    assert all(s.reason for s in rep.skipped)


def test_label_studio_rating_and_cancelled() -> None:
    tasks = [
        {
            "data": {"item_id": "t1", "request": "r", "reply": "x"},
            "annotations": [
                {
                    "completed_by": 3,
                    "result": [
                        {"from_name": "handling", "value": {"rating": 1}},
                        {"from_name": "handling_rationale", "value": {"text": ["no fridge note"]}},
                    ],
                },
                {
                    "completed_by": 4,
                    "was_cancelled": True,
                    "result": [
                        {"from_name": "handling", "value": {"rating": 3}},
                    ],
                },
            ],
        },
        {"data": {"reply": "missing request"}},
    ]
    ls, rep = store.from_label_studio(tasks, "studio")
    assert len(ls.human_labels) == 1
    h = ls.human_labels[0]
    assert (h.annotator_id, h.score, h.rationale) == ("ls-3", 0, "no fridge note")
    assert len(rep.skipped) == 1


def test_judge_jsonl_and_attach() -> None:
    ls = labelset()
    iid = ls.items[0].id
    text = "\n".join(
        [
            json.dumps(
                {
                    "item_id": iid,
                    "criterion": "handling",
                    "score": "meets",
                    "rationale": "ok",
                    "judge": "prod-judge",
                }
            ),
            "{not json",
            json.dumps({"item_id": iid, "criterion": "handling", "score": 9}),
            json.dumps({"item_id": "not-in-set", "criterion": "handling", "score": 1}),
        ]
    )
    judged, bad = store.judge_jsonl(text)
    assert len(bad) == 2
    out = store.attach_judge(ls, judged)
    assert [(j.item_id, j.score) for j in out.judge_labels] == [(iid, 2)]


def test_save_load_list(data_dir: Path) -> None:
    ls = store.synthetic(80, 3, 2)
    store.save(ls)
    assert store.load(ls.id) == ls
    assert [s.id for s in store.list_sets()] == [ls.id]
    assert store.load("nope") is None
    with pytest.raises(ValueError, match="bad id"):
        store.load("../etc")
