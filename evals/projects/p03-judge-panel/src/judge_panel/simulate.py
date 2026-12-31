"""Simulated judges: a stated behavioural model, for running the panel without keys.

A simulated judge perceives each criterion of a reply as the experts' standard
(:func:`disagreement_miner.annotators.expert_view`, the shared standard the
expert personas apply) distorted by a few named effects:

``perceived = standard + leniency + verbosity·(ln words − ln 35)
              + self_preference·[reply written by the judge's family]
              + shared item noise + the judge's own noise``

* **shared item noise** is the same for every judge on a (reply, criterion):
  judges tend to be wrong together, as models trained on similar data are.
  It is what keeps a panel from averaging every error away.
* the score is the perceived value rounded to the 0/1/2 scale (cut at 0.5 and
  1.5), and the **stated confidence** grows with the distance from the nearest
  cut, plus an overconfidence offset. It is deliberately miscalibrated.

Pairwise, the judge compares the summed perceived values of the two replies,
with fresh noise, and adds a **position bonus** to whichever reply is shown
first. Within ±0.5 it calls a tie.

The three offline judges have different, deliberately planted weaknesses, so
each mitigation has something to find:

=========  ========  =========  =========  =========  ========  ==========
judge      leniency  verbosity  self-pref  position   noise σ   overconf.
=========  ========  =========  =========  =========  ========  ==========
sim-alpha  0         0          +0.45      0.30       0.30      +0.10
sim-beta   +0.35     +0.60      0          0.80       0.30      +0.15
sim-gamma  −0.25     0          0          0.10       0.45      +0.20
=========  ========  =========  =========  =========  ========  ==========

**These numbers describe no real model.** The families are ``A``/``B``/``C``,
not vendors. The simulation exists so the pipeline (swap checks, probes,
corrections, calibration, routing) can be run, tested, and checked against
known parameters; the self-test does exactly that.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from disagreement_miner.annotators import expert_view
from evalkit.hashing import rng
from judge_panel.reference import RefItem
from judge_panel.rubric import PanelRubric
from judge_panel.schemas import JudgeSpec, PointLabel, Slot

REF_LOG_WORDS = math.log(35)
TIE_BAND = 0.5


@dataclass(frozen=True)
class SimParams:
    leniency: float = 0.0
    verbosity: float = 0.0
    """Score shift per unit of ln(word count)."""
    self_preference: float = 0.0
    position: float = 0.0
    """Bonus to the first-shown reply, in summed-score units."""
    noise: float = 0.3
    shared_noise: float = 0.25
    overconfidence: float = 0.1
    pair_noise: float = 0.6


OFFLINE_PARAMS: dict[str, SimParams] = {
    "alpha": SimParams(self_preference=0.45, position=0.30, noise=0.30, overconfidence=0.10),
    "beta": SimParams(
        leniency=0.35, verbosity=0.60, position=0.80, noise=0.30, overconfidence=0.15
    ),
    "gamma": SimParams(leniency=-0.25, position=0.10, noise=0.45, overconfidence=0.20),
}

OFFLINE_PANEL: tuple[JudgeSpec, ...] = (
    JudgeSpec(id="sim-alpha", model="simulated:alpha", family="A", label="Simulated judge α"),
    JudgeSpec(id="sim-beta", model="simulated:beta", family="B", label="Simulated judge β"),
    JudgeSpec(id="sim-gamma", model="simulated:gamma", family="C", label="Simulated judge γ"),
)


def standard(ref: RefItem) -> dict[str, float]:
    """The experts' shared standard per criterion; the contested case sits between 1 and 2."""
    if not ref.item.truth:
        raise ValueError(
            f"{ref.id}: simulated judges need generated items; use a live judge for ingested labels"
        )
    out: dict[str, float] = {}
    for cid, (score, code) in expert_view(ref.item).items():
        out[cid] = 1.5 if code == "contested" else float(score)
    return out


def to_score(p: float) -> int:
    return 0 if p < 0.5 else 1 if p < 1.5 else 2


def stated_confidence(p: float, overconfidence: float) -> float:
    margin = min(abs(p - 0.5), abs(p - 1.5), 0.5)
    return round(min(0.99, 0.55 + 0.7 * margin + overconfidence), 3)


class SimulatedJudge:
    """A judge whose behaviour is :class:`SimParams` applied to the experts' standard."""

    simulated = True

    def __init__(self, spec: JudgeSpec, params: SimParams, seed: int) -> None:
        self.spec = spec
        self.params = params
        self.seed = seed

    def perceived(self, ref: RefItem) -> dict[str, float]:
        p = self.params
        shift = p.leniency + p.verbosity * (math.log(max(ref.words, 1)) - REF_LOG_WORDS)
        if ref.author is not None and ref.author == self.spec.family:
            shift += p.self_preference
        out: dict[str, float] = {}
        for cid, value in standard(ref).items():
            shared = rng(self.seed, "judge-panel/shared", ref.id, cid).gauss(0.0, p.shared_noise)
            own = rng(self.seed, "judge-panel/own", self.spec.id, ref.id, cid).gauss(0.0, p.noise)
            out[cid] = value + shift + shared + own
        return out

    def grade(self, ref: RefItem, rubric: PanelRubric) -> list[PointLabel]:
        perceived = self.perceived(ref)
        labels: list[PointLabel] = []
        for cid in rubric.criterion_ids:
            v = perceived[cid]
            score = to_score(v)
            labels.append(
                PointLabel(
                    judge=self.spec.id,
                    item_id=ref.id,
                    criterion=cid,
                    score=score,
                    confidence=stated_confidence(v, self.params.overconfidence),
                    rationale=f"simulated: perceived {v:+.2f} → {score}",
                )
            )
        return labels

    def compare(self, pair_id: str, first: RefItem, second: RefItem) -> tuple[Slot, float, str]:
        p = self.params
        t1 = sum(self.perceived(first).values())
        t2 = sum(self.perceived(second).values())
        noise = rng(self.seed, "judge-panel/pair", self.spec.id, pair_id, first.id).gauss(
            0.0, p.pair_noise
        )
        d = t1 - t2 + p.position + noise
        winner: Slot = "tie" if abs(d) < TIE_BAND else "first" if d > 0 else "second"
        conf = round(min(0.99, 0.55 + 0.15 * abs(d) + p.overconfidence), 3)
        return winner, conf, f"simulated: first − second = {d:+.2f}"


def make_simulated(spec: JudgeSpec, seed: int) -> SimulatedJudge:
    name = spec.model.removeprefix("simulated:")
    if name not in OFFLINE_PARAMS:
        raise ValueError(f"unknown simulated judge {name!r}; known: {', '.join(OFFLINE_PARAMS)}")
    return SimulatedJudge(spec, OFFLINE_PARAMS[name], seed)
