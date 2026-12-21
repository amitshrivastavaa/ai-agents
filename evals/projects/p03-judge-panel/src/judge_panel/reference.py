"""The reference set: replies with expert labels, the panel is calibrated and scored against.

Two kinds of comparison are built on the same replies:

* **Pointwise.** Every reply is scored on every rubric criterion by several
  expert annotators. This is what judge scores are calibrated against.
* **Pairwise.** Two replies to the same request, compared:

  - *quality pairs*: two independently drawn replies to one request; the
    experts prefer the one their labels score higher;
  - *verbosity probes*: a reply and the **same reply padded** with an opener,
    filler and a closer. The content is identical, so a judge that prefers the
    padded copy is rewarding length. The experts mark padding down on
    communication, so their preference is the concise copy.

Offline, the replies and labels come from Project 08's generator and its
simulated expert panel (five personas with their own leanings, a careless
annotator, and one kind of reply on which experts genuinely split). Each reply
is also given an **author family**, the model vendor that wrote it, drawn at
random. Self-preference is a judge favouring replies from its own vendor, and
it can only be measured where authorship is known.

Every item belongs to one split, by a hash of its base request: the
**calibration** split fits the panel's corrections, the **test** split reports
them. A pair's items always share a split.

A real reference set plugs in through Project 08's label ingestion (JSON, CSV,
Label Studio): :func:`from_labelset` turns a stored label set into a reference
set with pointwise items only.
"""

from __future__ import annotations

import math
from collections import defaultdict
from functools import cached_property
from typing import Literal

from pydantic import Field

from disagreement_miner.annotators import annotate
from disagreement_miner.corpus import generate, variant
from disagreement_miner.schemas import CRITERION_IDS, HumanLabel, Item, LabelSet
from evalkit.hashing import rng, stable_hash
from evalkit.schemas._base import Contract

Split = Literal["calibration", "test"]
Role = Literal["base", "variant", "probe"]
PairKind = Literal["quality", "verbosity"]
Preference = Literal["A", "B", "tie"]

FAMILIES: tuple[str, ...] = ("A", "B", "C")
"""Offline author families. They map to no real vendor."""

_OPENER = "Thanks for reaching out — I'd be really happy to help you with this one."
_FILLER = (
    "Procurement decisions like this can involve many factors, so it's always worth weighing "
    "price, availability and timing together, and every organisation's needs are a little "
    "different."
)
_CLOSER = (
    "I hope this helps, and please don't hesitate to reach out if there's anything else at "
    "all that I can do for you."
)


class RefItem(Contract):
    item: Item
    split: Split
    role: Role = "base"
    base_id: str | None = None
    author: str | None = None
    """Vendor family that wrote the reply, when known."""

    @property
    def id(self) -> str:
        return self.item.id

    @property
    def words(self) -> int:
        return len(self.item.reply.split())


class PairCase(Contract):
    id: str
    kind: PairKind
    a: str
    b: str
    split: Split


class ReferenceSpec(Contract):
    n_base: int = Field(default=300, ge=10, le=5000)
    quality_pairs: int = Field(default=120, ge=0, le=5000)
    verbosity_probes: int = Field(default=80, ge=0, le=5000)
    annotators_per_item: int = Field(default=3, ge=2, le=5)
    calibration_share: float = Field(default=0.5, gt=0.1, lt=0.9)
    seed: int = 7


class ReferenceSet(Contract):
    id: str
    name: str
    source: Literal["synthetic", "labelset"]
    spec: ReferenceSpec | None = None
    criteria: list[str]
    items: list[RefItem]
    human_labels: list[HumanLabel]
    pairs: list[PairCase] = Field(default_factory=list)

    # ------------------------------------------------------------ lookups

    @cached_property
    def by_id(self) -> dict[str, RefItem]:
        return {r.id: r for r in self.items}

    @cached_property
    def labels_by_cell(self) -> dict[tuple[str, str], list[HumanLabel]]:
        out: dict[tuple[str, str], list[HumanLabel]] = defaultdict(list)
        for h in self.human_labels:
            out[(h.item_id, h.criterion)].append(h)
        return dict(out)

    @cached_property
    def annotators(self) -> list[str]:
        return sorted({h.annotator_id for h in self.human_labels})

    def consensus(self, item_id: str, criterion: str) -> int | None:
        """The score more than half of the item's annotators gave, else ``None`` (split)."""
        labels = self.labels_by_cell.get((item_id, criterion), [])
        if not labels:
            return None
        counts: dict[int, int] = defaultdict(int)
        for h in labels:
            counts[h.score] += 1
        score, n = max(counts.items(), key=lambda kv: kv[1])
        return score if n * 2 > len(labels) else None

    def human_mean(self, item_id: str, criterion: str) -> float | None:
        labels = self.labels_by_cell.get((item_id, criterion), [])
        return sum(h.score for h in labels) / len(labels) if labels else None

    def human_total(self, item_id: str) -> float:
        """Sum over criteria of the mean expert score: the experts' overall view of a reply."""
        return sum(self.human_mean(item_id, c) or 0.0 for c in self.criteria)

    def human_preference(self, pair: PairCase, tie_margin: float = 0.5) -> Preference:
        d = self.human_total(pair.a) - self.human_total(pair.b)
        return "tie" if abs(d) < tie_margin else "A" if d > 0 else "B"

    def split_items(self, split: Split | None) -> list[RefItem]:
        return [r for r in self.items if split is None or r.split == split]


# --------------------------------------------------------------------- builders


def _split(base_id: str, seed: int, share: float) -> Split:
    return "calibration" if rng(seed, "judge-panel/split", base_id).random() < share else "test"


def pad(item: Item) -> Item:
    """The same reply with an opener, filler and a closer: longer, no new content."""
    if item.truth.get("style") == "padded":
        raise ValueError("item is already padded")
    reply = f"{_OPENER} {item.reply} {_FILLER} {_CLOSER}"
    truth = dict(item.truth, style="padded") if item.truth else {}
    return item.model_copy(
        update={
            "id": f"it-{stable_hash([item.id, 'padded'], length=10)}",
            "reply": reply,
            "truth": truth,
        }
    )


def build(spec: ReferenceSpec | None = None, name: str | None = None) -> ReferenceSet:
    """A synthetic reference set, identical for the same spec."""
    spec = spec or ReferenceSpec()
    seed = spec.seed
    bases = generate(spec.n_base, seed)
    items: list[RefItem] = []
    pairs: list[PairCase] = []

    def author(item_id: str) -> str:
        return rng(seed, "judge-panel/author", item_id).choice(FAMILIES)

    for b in bases:
        items.append(
            RefItem(item=b, split=_split(b.id, seed, spec.calibration_share), author=author(b.id))
        )
    order = list(range(len(bases)))
    rng(seed, "judge-panel/pairs").shuffle(order)
    quality_from = order[: spec.quality_pairs]
    probe_from = [i for i in order if bases[i].truth.get("style") != "padded"][
        : spec.verbosity_probes
    ]
    for i in quality_from:
        base = items[i]
        other = variant(base.item, seed + 1)
        items.append(
            RefItem(
                item=other,
                split=base.split,
                role="variant",
                base_id=base.id,
                author=author(other.id),
            )
        )
        first, second = (base.id, other.id)
        if rng(seed, "judge-panel/ab", base.id).random() >= 0.5:
            first, second = second, first
        pairs.append(
            PairCase(
                id=f"pq-{stable_hash([first, second], length=10)}",
                kind="quality",
                a=first,
                b=second,
                split=base.split,
            )
        )
    for i in probe_from:
        base = items[i]
        padded = pad(base.item)
        items.append(
            RefItem(
                item=padded, split=base.split, role="probe", base_id=base.id, author=base.author
            )
        )
        first, second = (base.id, padded.id)
        if rng(seed, "judge-panel/ab", padded.id).random() >= 0.5:
            first, second = second, first
        pairs.append(
            PairCase(
                id=f"pv-{stable_hash([first, second], length=10)}",
                kind="verbosity",
                a=first,
                b=second,
                split=base.split,
            )
        )

    seen: set[str] = set()
    unique: list[RefItem] = []
    for r in items:
        if r.id not in seen:
            seen.add(r.id)
            unique.append(r)
    labels = annotate([r.item for r in unique], spec.annotators_per_item, seed)
    return ReferenceSet(
        id=f"ref-{stable_hash(spec.model_dump(mode='json'), length=10)}",
        name=name or f"synthetic procurement replies ({len(unique)} replies, {len(pairs)} pairs)",
        source="synthetic",
        spec=spec,
        criteria=list(CRITERION_IDS),
        items=unique,
        human_labels=labels,
        pairs=pairs,
    )


def from_labelset(ls: LabelSet, calibration_share: float = 0.5, seed: int = 7) -> ReferenceSet:
    """A reference set from real (ingested) or stored labels: pointwise items only.

    Authorship is read from ``truth["author"]`` when an item carries it.
    """
    if not ls.human_labels:
        raise ValueError("a reference set needs human labels")
    per_item: dict[str, set[str]] = defaultdict(set)
    for h in ls.human_labels:
        per_item[h.item_id].add(h.annotator_id)
    if max(len(v) for v in per_item.values()) < 2:
        raise ValueError("a reference set needs at least two annotators on some items")
    items = [
        RefItem(
            item=i,
            split=_split(i.id, seed, calibration_share),
            author=i.truth.get("author") if i.truth else None,
        )
        for i in ls.items
        if i.id in per_item
    ]
    return ReferenceSet(
        id=f"ref-{stable_hash([ls.id, ls.fingerprint, calibration_share, seed], length=10)}",
        name=ls.name,
        source="labelset",
        criteria=[c.id for c in ls.criteria],
        items=items,
        human_labels=ls.human_labels,
    )


def log_words(r: RefItem) -> float:
    return math.log(max(r.words, 1))
