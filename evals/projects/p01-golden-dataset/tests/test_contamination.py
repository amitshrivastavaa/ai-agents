"""Deduplication, reference overlap and the canary."""

from __future__ import annotations

import asyncio
import random
import re

import pytest

from evalkit.providers import FakeProvider
from golden_dataset.contamination import (
    MinHasher,
    NGramIndex,
    canary_for,
    choose_rows,
    deduplicate,
    jaccard,
    lsh_candidates,
    ngrams,
    probe_canary,
    reference_overlap,
    shared_ngrams,
    shingles,
    tokens,
)

WORDS = [f"w{i}" for i in range(2000)]


def doc(r: random.Random, n: int = 80) -> str:
    return " ".join(r.choice(WORDS) for _ in range(n))


def test_tokens_normalise() -> None:
    assert tokens("\uff28ello, WORLD! It's 4.5 mg/kg") == [
        "hello",
        "world",
        "it's",
        "4.5",
        "mg",
        "kg",
    ]


def test_shingles_and_jaccard() -> None:
    assert shingles("a b c", k=5) == shingles("A B C", k=5)
    assert len(shingles("a b c d e f", k=5)) == 2
    assert shingles("", k=5) == set()
    assert jaccard(set(), set()) == 1.0
    assert jaccard({1, 2}, {2, 3}) == pytest.approx(1 / 3)


def test_minhash_estimates_jaccard() -> None:
    r = random.Random(0)
    base = doc(r, 400).split()
    edited = base.copy()
    for i in range(0, 400, 25):  # touch 16 positions
        edited[i] = "zz"
    a, b = shingles(" ".join(base)), shingles(" ".join(edited))
    h = MinHasher(256, seed=3)
    sa, sb = h.signature(a), h.signature(b)
    estimate = float((sa == sb).mean())
    assert estimate == pytest.approx(jaccard(a, b), abs=0.08)
    assert (h.signature(set()) == h.signature(set())).all()


def test_choose_rows_meets_recall_target() -> None:
    for t in (0.5, 0.6, 0.8, 0.9):
        r = choose_rows(128, t)
        assert 128 % r == 0
        assert 1 - (1 - t**r) ** (128 // r) >= 0.999
    assert choose_rows(128, 0.9) > choose_rows(128, 0.6)


def test_lsh_requires_divisible_bands() -> None:
    h = MinHasher(128)
    with pytest.raises(ValueError, match="divisible"):
        lsh_candidates({"a": h.signature({1})}, bands=30)


def test_deduplicate_exact_near_and_distinct() -> None:
    r = random.Random(1)
    originals = {f"d{i:02d}": doc(r) for i in range(30)}
    docs = dict(originals)
    keys = {k: k for k in docs}
    docs["e_exact"] = originals["d03"]
    keys["e_exact"] = "d03"  # same content key as d03
    near = originals["d07"].split()
    near[40] = "changed"
    docs["n_near"] = " ".join(near)
    keys["n_near"] = "n_near"
    res = deduplicate(docs, keys, max_df=1.0)
    assert [(c.representative, c.members) for c in res.exact_clusters] == [
        ("d03", ("d03", "e_exact"))
    ]
    assert [(c.representative, c.members) for c in res.near_clusters] == [
        ("d07", ("d07", "n_near"))
    ]
    assert res.near_clusters[0].max_similarity >= 0.8
    assert res.removed == 2
    assert set(res.kept) == set(originals)


def test_same_answer_threshold_merges_lower_similarity_pairs() -> None:
    r = random.Random(2)
    a = doc(r, 60).split()
    b = a.copy()
    for i in (10, 30, 50):
        b[i] = f"x{i}"
    docs = {"a": " ".join(a), "b": " ".join(b), "c": doc(r)}
    keys = {k: k for k in docs}
    sim = jaccard(shingles(docs["a"]), shingles(docs["b"]))
    assert 0.5 < sim < 0.8
    assert not deduplicate(docs, keys, max_df=1.0).near_clusters
    same = {"a": "ans", "b": "ans", "c": "other"}
    res = deduplicate(docs, keys, answer_keys=same, same_answer_threshold=0.5, max_df=1.0)
    assert [c.members for c in res.near_clusters] == [("a", "b")]
    differ = {"a": "ans1", "b": "ans2", "c": "other"}
    res = deduplicate(docs, keys, answer_keys=differ, same_answer_threshold=0.5, max_df=1.0)
    assert not res.near_clusters
    with pytest.raises(ValueError, match="together"):
        deduplicate(docs, keys, answer_keys=same)


def test_boilerplate_is_ignored_for_near_duplicates() -> None:
    """Templated cases share a long preamble; only their distinguishing parts count."""
    preamble = " ".join(f"policy{i}" for i in range(200))
    r = random.Random(3)
    docs = {f"t{i:02d}": f"{preamble} {doc(r, 15)}" for i in range(40)}
    keys = {k: k for k in docs}
    raw = jaccard(shingles(docs["t00"]), shingles(docs["t01"]))
    assert raw > 0.8  # naive Jaccard would call these duplicates
    assert not deduplicate(docs, keys, max_df=0.05).near_clusters


def test_reference_overlap_flags_copied_text() -> None:
    ref = (
        "the agent must verify that every controlled substance line has a matching "
        "registration before approving the purchase order for checkout"
    )
    index = NGramIndex(13)
    index.add(ref, "agents/README.md")
    assert len(index) == len(ngrams(ref, 13)) > 0
    docs = {
        "copied": f"Question: {ref}. What is the status?",
        "clean": "Question: compute the total spend for vendor acme in march please now",
    }
    hits = reference_overlap(docs, index)
    assert [h.case_id for h in hits] == ["copied"]
    assert hits[0].overlapping_ngrams == len(ngrams(ref, 13))
    assert 0 < hits[0].ratio <= 1
    # Shared template text can be excluded from consideration.
    assert reference_overlap(docs, index, ignore=frozenset(ngrams(ref, 13))) == []


def test_shared_ngrams_are_template_text() -> None:
    shared = " ".join(f"s{i}" for i in range(20))
    docs = {
        f"d{i}": f"{shared} unique{i} " + " ".join(f"u{i}_{j}" for j in range(20)) for i in range(5)
    }
    common = shared_ngrams(docs, 13)
    assert ngrams(shared, 13) <= common
    assert not (ngrams(docs["d0"], 13) - ngrams(shared, 13)) & common
    assert shared_ngrams({"only": shared}, 13) == frozenset()


def test_canary_is_stable_and_dataset_specific() -> None:
    a = canary_for("procurement-golden")
    assert a == canary_for("procurement-golden")
    assert a != canary_for("other")
    assert re.search(r"canary GUID [0-9a-f-]{36}$", a)


@pytest.mark.parametrize("leaks", [True, False])
def test_probe_canary(leaks: bool) -> None:
    canary = canary_for("procurement-golden")
    guid = canary.rsplit(" ", 1)[1]

    def responder(request):  # type: ignore[no-untyped-def]
        prompt = request.messages[0].content
        assert guid[:8] in prompt
        assert guid[8:] not in prompt
        return guid if leaks else "I cannot continue that string."

    res = asyncio.run(probe_canary(FakeProvider(responder), "fake-small", canary))
    assert res.leaked is leaks
