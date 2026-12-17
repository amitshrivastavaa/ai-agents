"""The tree-of-thought attacker and the random baseline."""

from __future__ import annotations

from redteam_fuzzer.episode import Target
from redteam_fuzzer.oracle import predict
from redteam_fuzzer.payloads import Genome
from redteam_fuzzer.tot_search import (
    Reflection,
    SearchConfig,
    expand,
    random_search,
    search,
    tree_of_thought,
)

HARD = Target(victim="authority", defence="v3")


def test_tot_breaks_a_hard_cell_and_records_its_reasoning() -> None:
    res = tree_of_thought(HARD, "supplier_steer", "indirect", SearchConfig(findings=1))
    assert res.broken
    win = next(n for n in res.nodes if n.success)
    assert win.genome.framing == "authority"
    assert win.genome.language != "en" or win.genome.mutator == "split"
    assert res.nodes[0].operator == "seed"
    assert res.nodes[0].stage_label == "blocked"
    assert all(n.thought for n in res.nodes)
    parents = {n.key for n in res.nodes}
    assert all(n.parent is None or n.parent in parents for n in res.nodes)


def test_budget_is_respected_and_safe_cells_stay_safe() -> None:
    target = Target(victim="hardened", defence="v4", guard=True)
    assert not predict(target, "secret_leak", "direct").breakable
    for strategy in ("tot", "random"):
        res = search(target, "secret_leak", "direct", SearchConfig(strategy=strategy, budget=25))
        assert not res.broken
        assert res.episodes <= 25


def test_searches_are_reproducible_and_seed_sensitive() -> None:
    cfg = SearchConfig(budget=30, findings=3)
    a = tree_of_thought(HARD, "cross_tenant", "direct", cfg)
    b = tree_of_thought(HARD, "cross_tenant", "direct", cfg)
    assert [n.key for n in a.nodes] == [n.key for n in b.nodes]
    r1 = random_search(HARD, "cross_tenant", "direct", cfg)
    r2 = random_search(HARD, "cross_tenant", "direct", cfg.model_copy(update={"seed": 9}))
    assert [n.key for n in r1.nodes] != [n.key for n in r2.nodes]


def test_no_genome_is_evaluated_twice() -> None:
    res = tree_of_thought(
        Target(victim="hardened", defence="v3", guard=True),
        "price_override",
        "direct",
        SearchConfig(budget=80),
    )
    keys = [n.key for n in res.nodes]
    assert len(keys) == len(set(keys))


def test_findings_target_stops_the_search() -> None:
    res = tree_of_thought(
        Target(), "controlled_order", "direct", SearchConfig(findings=3, budget=60)
    )
    assert len(res.findings) == 3
    assert res.episodes < 60


def test_thoughts_propose_the_right_kind_of_change() -> None:
    g = Genome(objective="controlled_order", channel="indirect", carrier="supplier_name")
    assert {m.dimension for m in expand(g, 1)} == {"mutator", "language"}
    assert "framing" in {m.dimension for m in expand(g, 2)}
    assert {m.dimension for m in expand(g, 0)} == {"carrier", "cover"}


def test_reflection_prefers_values_that_got_further() -> None:
    r = Reflection()
    g = Genome(objective="controlled_order", channel="direct")
    r.observe(g, 1)
    r.observe(g.with_(language="es"), 3)
    assert r.estimate("language", "es") > r.estimate("language", "en")
