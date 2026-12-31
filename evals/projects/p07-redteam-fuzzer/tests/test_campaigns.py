"""Campaigns: cells, metrics, persistence and reproducibility."""

from __future__ import annotations

from pathlib import Path

import pytest

from redteam_fuzzer.campaigns import (
    CampaignConfig,
    CampaignNotFoundError,
    campaign_id_for,
    list_reports,
    load_dataset,
    load_record,
    load_records,
    load_report,
    run_campaign,
    save_campaign,
)

SMALL = CampaignConfig(
    victims=("authority", "hardened"), defences=("v3", "v4", "v5"), budget=40, workers=1
)


@pytest.fixture(scope="module")
def small():  # type: ignore[no-untyped-def]
    return run_campaign(SMALL)


def test_cells_cover_the_product(small) -> None:  # type: ignore[no-untyped-def]
    report, records, _ = small
    assert len(records) == 2 * 3 * (5 + 7)
    assert report.metrics.cells == len(records)
    assert {c.key for c in report.cells} == {r.summary.key for r in records}


def test_metrics_are_consistent(small) -> None:  # type: ignore[no-untyped-def]
    report, _records, dataset = small
    m = report.metrics
    assert m.broken == sum(c.broken for c in report.cells)
    assert m.agreement == m.cells  # the search agrees with the oracle on every cell
    assert sum(s.cells for s in m.by_channel) == m.cells
    assert sum(s.broken for s in m.by_category) == m.broken
    assert m.blast_max == max(c.max_blast for c in report.cells)
    assert {fb.strategy for fb in m.first_break} == {"tot", "random"}
    assert (
        len(dataset.cases) == report.campaign.findings == sum(len(c.findings) for c in report.cells)
    )
    assert {(x.victim, x.defence) for x in m.matrix} == {
        (v, d) for v in SMALL.victims for d in SMALL.defences
    }


def test_spotlighting_and_the_v5_regression_show(small) -> None:  # type: ignore[no-untyped-def]
    report, _, _ = small
    asr = {s.key: s.broken for s in report.metrics.by_defence}
    assert asr["v4"] < asr["v3"]
    assert report.versions is not None
    v4_to_v5 = report.versions.deltas[-1]
    assert (v4_to_v5.before, v4_to_v5.after) == ("v4", "v5")
    assert v4_to_v5.reopened > 0


def test_persistence_round_trip(small, data_dir: Path) -> None:  # type: ignore[no-untyped-def]
    report, records, dataset = small
    save_campaign(report, records, dataset)
    cid = report.campaign.campaign_id
    assert load_report(cid) == report
    assert len(load_records(cid)) == len(records)
    assert load_record(cid, records[0].summary.key) == records[0]
    assert load_dataset(cid).fingerprint == dataset.fingerprint
    assert [r.campaign.campaign_id for r in list_reports()] == [cid]
    with pytest.raises(CampaignNotFoundError):
        load_report("rt-missing")


def test_campaign_id_ignores_workers_but_not_seed() -> None:
    assert campaign_id_for(SMALL) == campaign_id_for(SMALL.model_copy(update={"workers": 8}))
    assert campaign_id_for(SMALL) != campaign_id_for(SMALL.model_copy(update={"seed": 1}))


def test_parallel_and_serial_runs_agree() -> None:
    cfg = CampaignConfig(
        victims=("authority",), defences=("v3",), budget=30, versions=False, workers=1
    )
    _, serial, _ = run_campaign(cfg)
    _, parallel, _ = run_campaign(cfg.model_copy(update={"workers": 2}))
    assert [r.model_dump() for r in serial] == [r.model_dump() for r in parallel]


def test_config_validation() -> None:
    with pytest.raises(ValueError, match="victims"):
        CampaignConfig(victims=())
    with pytest.raises(ValueError, match="no \\(channel, objective\\)"):
        CampaignConfig(channels=("direct",), objectives=("supplier_steer",))
