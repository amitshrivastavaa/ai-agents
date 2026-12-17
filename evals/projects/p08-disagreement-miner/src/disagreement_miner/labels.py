"""Label sets: generate them, ingest real ones, store them.

Real labels come in three shapes, all mapped onto :class:`LabelSet`:

- **Native JSON**: ``{"items": [...], "human_labels": [...], "judge_labels": [...]}``,
  the same fields as :mod:`disagreement_miner.schemas` (what ``export`` writes).
- **CSV**: one file of items (``id, request, reply``; optional ``scenario``) and
  one of labels (``item_id, annotator_id, criterion, score``; optional
  ``confidence, rationale``).
- **Label Studio JSON export**: a list of tasks whose ``data`` carries
  ``item_id`` (or ``id``), ``request`` and ``reply``; each annotation's results
  are ``choices`` (``fail``/``partial``/``meets``) or a ``rating`` of 1–3 named
  after the criterion, with an optional ``<criterion>_rationale`` text area.

Judge outputs come as JSON lines (``item_id, criterion, score, rationale,
judge, rubric_version``), for example from Project 03's judge panel.

Scores are ``0``/``1``/``2`` or ``fail``/``partial``/``meets``. Rows that do
not fit are skipped and reported, never silently coerced. Ingested items have
no catalogue context unless the native JSON carries one, so only a live judge
can re-score them; mining works on any label set.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from disagreement_miner.annotators import annotate
from disagreement_miner.corpus import generate
from disagreement_miner.schemas import (
    CRITERION_IDS,
    SCALE_LABELS,
    HumanLabel,
    Item,
    JudgeLabel,
    LabelSet,
)
from evalkit.config import get_settings
from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract

Format = Literal["native", "csv", "label-studio", "judge-jsonl"]
_WORDS = {"fail": 0, "partial": 1, "meets": 2}


def now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def synthetic(n: int = 600, seed: int = 7, per_item: int = 3, name: str | None = None) -> LabelSet:
    """Generated items labelled by the simulated panel (no judge labels yet)."""
    items = generate(n, seed)
    human = annotate(items, per_item, seed)
    return LabelSet(
        id=f"ls-syn-{stable_hash([n, seed, per_item], length=8)}",
        name=name or f"Synthetic panel · {n} replies · seed {seed}",
        source="synthetic",
        created_at=now(),
        items=items,
        human_labels=human,
        notes=f"{per_item} simulated annotators per item from a panel of 5; seed {seed}.",
    )


# ------------------------------------------------------------------ ingestion


class Skipped(Contract):
    where: str
    reason: str


class IngestReport(Contract):
    format: Format
    items: int
    human_labels: int
    judge_labels: int
    annotators: int
    skipped: list[Skipped]
    warnings: list[str]


def score_of(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("score must be 0, 1, 2 or fail/partial/meets")
    if isinstance(value, int | float) and float(value).is_integer() and int(value) in (0, 1, 2):
        return int(value)
    text = str(value).strip().lower()
    if text in _WORDS:
        return _WORDS[text]
    if text in {"0", "1", "2"}:
        return int(text)
    raise ValueError(f"score {value!r} is not 0, 1, 2 or fail/partial/meets")


def _warn(ls: LabelSet) -> list[str]:
    out: list[str] = []
    per: dict[tuple[str, str], int] = {}
    for h in ls.human_labels:
        per[(h.item_id, h.criterion)] = per.get((h.item_id, h.criterion), 0) + 1
    single = sum(1 for v in per.values() if v < 2)
    if single:
        out.append(
            f"{single} item×criterion pair(s) have one human label: that label is taken as "
            "the consensus, and they add nothing to the human-agreement estimate."
        )
    unlabelled = {i.id for i in ls.items} - {h.item_id for h in ls.human_labels}
    if unlabelled:
        out.append(f"{len(unlabelled)} item(s) have no human labels and are ignored by mining.")
    if not any(i.context for i in ls.items):
        out.append(
            "No item has catalogue context: the offline judge cannot re-score these items; "
            "use the ingested judge labels or a live judge."
        )
    return out


def _build(
    fmt: Format,
    name: str,
    items: list[Item],
    human: list[HumanLabel],
    judge: list[JudgeLabel],
    skipped: list[Skipped],
) -> tuple[LabelSet, IngestReport]:
    unique: dict[str, Item] = {}
    for i in items:
        if i.id in unique:
            skipped.append(Skipped(where=f"item {i.id}", reason="duplicate item id"))
        else:
            unique[i.id] = i
    items = list(unique.values())
    ids = set(unique)
    keep_h: list[HumanLabel] = []
    seen: set[tuple[str, str, str]] = set()
    for h in human:
        key = (h.item_id, h.annotator_id, h.criterion)
        if h.item_id not in ids:
            skipped.append(Skipped(where=f"label {key}", reason="unknown item"))
        elif key in seen:
            skipped.append(Skipped(where=f"label {key}", reason="duplicate label"))
        else:
            seen.add(key)
            keep_h.append(h)
    keep_j = [j for j in judge if j.item_id in ids]
    for j in judge:
        if j.item_id not in ids:
            skipped.append(Skipped(where=f"judge {j.item_id}/{j.criterion}", reason="unknown item"))
    ls = LabelSet(
        id=f"ls-in-{stable_hash([name, [i.id for i in items], len(keep_h)], length=8)}",
        name=name,
        source="ingested",
        created_at=now(),
        items=items,
        human_labels=keep_h,
        judge_labels=keep_j,
        notes=f"ingested from {fmt}",
    )
    report = IngestReport(
        format=fmt,
        items=len(items),
        human_labels=len(keep_h),
        judge_labels=len(keep_j),
        annotators=len(ls.annotators),
        skipped=skipped,
        warnings=_warn(ls),
    )
    return ls, report


def _criterion(c: Any) -> str:
    cid = str(c).strip()
    if cid not in CRITERION_IDS:
        raise ValueError(f"unknown criterion {cid!r}; expected one of {', '.join(CRITERION_IDS)}")
    return cid


def from_native(data: dict[str, Any], name: str) -> tuple[LabelSet, IngestReport]:
    skipped: list[Skipped] = []
    items: list[Item] = []
    for k, row in enumerate(data.get("items", [])):
        try:
            items.append(Item.model_validate(row))
        except ValidationError as exc:
            skipped.append(Skipped(where=f"items[{k}]", reason=_first(exc)))
    human: list[HumanLabel] = []
    for k, row in enumerate(data.get("human_labels", [])):
        try:
            row = dict(row)
            row["score"] = score_of(row.get("score"))
            row["criterion"] = _criterion(row.get("criterion"))
            human.append(HumanLabel.model_validate(row))
        except (ValidationError, ValueError) as exc:
            skipped.append(Skipped(where=f"human_labels[{k}]", reason=_first(exc)))
    judge, more = _judge_rows(data.get("judge_labels", []), "judge_labels")
    return _build("native", name, items, human, judge, skipped + more)


def _first(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        e = exc.errors()[0]
        return f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
    return str(exc)


def _judge_rows(rows: list[Any], where: str) -> tuple[list[JudgeLabel], list[Skipped]]:
    out: list[JudgeLabel] = []
    skipped: list[Skipped] = []
    for k, row in enumerate(rows):
        try:
            row = dict(row)
            row["score"] = score_of(row.get("score"))
            row["criterion"] = _criterion(row.get("criterion"))
            row.setdefault("judge", "ingested")
            row.setdefault("rubric_version", "ingested")
            out.append(JudgeLabel.model_validate(row))
        except (ValidationError, ValueError, TypeError) as exc:
            skipped.append(Skipped(where=f"{where}[{k}]", reason=_first(exc)))
    return out, skipped


def from_csv(items_csv: str, labels_csv: str, name: str) -> tuple[LabelSet, IngestReport]:
    skipped: list[Skipped] = []
    items: list[Item] = []
    for k, row in enumerate(csv.DictReader(io.StringIO(items_csv)), start=2):
        try:
            items.append(
                Item(
                    id=row["id"].strip(),
                    scenario=(row.get("scenario") or "ingested").strip(),
                    request=row["request"],
                    reply=row["reply"],
                )
            )
        except (KeyError, ValidationError, AttributeError) as exc:
            skipped.append(Skipped(where=f"items.csv line {k}", reason=f"missing {exc}"))
    human: list[HumanLabel] = []
    for k, row in enumerate(csv.DictReader(io.StringIO(labels_csv)), start=2):
        try:
            conf = (row.get("confidence") or "").strip()
            human.append(
                HumanLabel(
                    item_id=row["item_id"].strip(),
                    annotator_id=row["annotator_id"].strip(),
                    criterion=_criterion(row["criterion"]),
                    score=score_of(row["score"]),
                    confidence=int(conf) if conf else None,
                    rationale=(row.get("rationale") or "").strip(),
                )
            )
        except KeyError as exc:
            skipped.append(Skipped(where=f"labels.csv line {k}", reason=f"missing column {exc}"))
        except (ValidationError, ValueError) as exc:
            skipped.append(Skipped(where=f"labels.csv line {k}", reason=_first(exc)))
    return _build("csv", name, items, human, [], skipped)


def from_label_studio(tasks: list[dict[str, Any]], name: str) -> tuple[LabelSet, IngestReport]:
    skipped: list[Skipped] = []
    items: list[Item] = []
    human: list[HumanLabel] = []
    for k, task in enumerate(tasks):
        data = task.get("data", {})
        iid = str(data.get("item_id") or data.get("id") or task.get("id") or "")
        if not iid or "reply" not in data or "request" not in data:
            skipped.append(Skipped(where=f"task[{k}]", reason="needs data.item_id, request, reply"))
            continue
        items.append(
            Item(id=iid, scenario="ingested", request=data["request"], reply=data["reply"])
        )
        for a in task.get("annotations", []):
            if a.get("was_cancelled"):
                continue
            who = a.get("completed_by")
            if isinstance(who, dict):
                who = who.get("id") or who.get("email")
            annotator = f"ls-{who}"
            notes = {
                r["from_name"][: -len("_rationale")]: " ".join(r["value"].get("text", []))
                for r in a.get("result", [])
                if str(r.get("from_name", "")).endswith("_rationale")
            }
            for r in a.get("result", []):
                crit = str(r.get("from_name", ""))
                if crit.endswith("_rationale"):
                    continue
                value = r.get("value", {})
                try:
                    if "choices" in value:
                        score = score_of(value["choices"][0])
                    elif "rating" in value:
                        score = score_of(int(value["rating"]) - 1)
                    else:
                        raise ValueError("result has neither choices nor rating")
                    human.append(
                        HumanLabel(
                            item_id=iid,
                            annotator_id=annotator,
                            criterion=_criterion(crit),
                            score=score,
                            rationale=notes.get(crit, ""),
                        )
                    )
                except (ValueError, ValidationError, IndexError) as exc:
                    skipped.append(
                        Skipped(where=f"task[{k}] {annotator} {crit}", reason=_first(exc))
                    )
    return _build("label-studio", name, items, human, [], skipped)


def judge_jsonl(text: str) -> tuple[list[JudgeLabel], list[Skipped]]:
    rows: list[Any] = []
    bad: list[Skipped] = []
    for k, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            bad.append(Skipped(where=f"line {k}", reason=f"not JSON: {exc.msg}"))
    out, skipped = _judge_rows(rows, "judge")
    return out, bad + skipped


def attach_judge(ls: LabelSet, labels: list[JudgeLabel]) -> LabelSet:
    ids = {i.id for i in ls.items}
    return ls.model_copy(update={"judge_labels": [j for j in labels if j.item_id in ids]})


# ------------------------------------------------------------------- exporters


def to_native(ls: LabelSet) -> dict[str, Any]:
    """The label set in the native JSON shape :func:`from_native` reads."""
    return {
        "name": ls.name,
        "items": [i.model_dump(mode="json") for i in ls.items],
        "human_labels": [h.model_dump(mode="json") for h in ls.human_labels],
        "judge_labels": [j.model_dump(mode="json", exclude={"clauses"}) for j in ls.judge_labels],
    }


def to_csv(ls: LabelSet) -> tuple[str, str]:
    """(items.csv, labels.csv) in the shape :func:`from_csv` reads. Catalogue context
    does not survive: CSV carries the text only."""
    a = io.StringIO()
    w = csv.writer(a)
    w.writerow(["id", "scenario", "request", "reply"])
    for i in ls.items:
        w.writerow([i.id, i.scenario, i.request, i.reply])
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow(["item_id", "annotator_id", "criterion", "score", "confidence", "rationale"])
    for h in ls.human_labels:
        w.writerow(
            [
                h.item_id,
                h.annotator_id,
                h.criterion,
                h.score,
                "" if h.confidence is None else h.confidence,
                h.rationale,
            ]
        )
    return a.getvalue(), b.getvalue()


def to_label_studio(ls: LabelSet) -> list[dict[str, Any]]:
    """Label Studio tasks: one per item, one annotation per annotator, a choice per
    criterion (fail / partial / meets) and a ``<criterion>_rationale`` text area.
    Annotators come back from :func:`from_label_studio` as ``ls-<id>``."""
    by: dict[str, dict[str, list[HumanLabel]]] = {}
    for h in ls.human_labels:
        by.setdefault(h.item_id, {}).setdefault(h.annotator_id, []).append(h)
    tasks: list[dict[str, Any]] = []
    for i in ls.items:
        anns = []
        for who, hs in sorted(by.get(i.id, {}).items()):
            result: list[dict[str, Any]] = []
            for h in hs:
                result.append(
                    {
                        "from_name": h.criterion,
                        "to_name": "reply",
                        "type": "choices",
                        "value": {"choices": [SCALE_LABELS[h.score]]},
                    }
                )
                if h.rationale:
                    result.append(
                        {
                            "from_name": f"{h.criterion}_rationale",
                            "to_name": "reply",
                            "type": "textarea",
                            "value": {"text": [h.rationale]},
                        }
                    )
            anns.append({"completed_by": who, "result": result})
        tasks.append(
            {"data": {"item_id": i.id, "request": i.request, "reply": i.reply}, "annotations": anns}
        )
    return tasks


# ---------------------------------------------------------------- persistence


def datasets_dir(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "disagreement-miner" / "datasets"


def _safe(ident: str) -> str:
    if not ident or "/" in ident or ".." in ident or "\\" in ident:
        raise ValueError(f"bad id {ident!r}")
    return ident


class LabelSetSummary(Contract):
    id: str
    name: str
    source: str
    created_at: str
    items: int
    human_labels: int
    judge_labels: int
    annotators: int
    with_context: int


def summarize(ls: LabelSet) -> LabelSetSummary:
    return LabelSetSummary(
        id=ls.id,
        name=ls.name,
        source=ls.source,
        created_at=ls.created_at,
        items=len(ls.items),
        human_labels=len(ls.human_labels),
        judge_labels=len(ls.judge_labels),
        annotators=len(ls.annotators),
        with_context=sum(1 for i in ls.items if i.context is not None),
    )


def save(ls: LabelSet, data_dir: Path | None = None) -> Path:
    d = datasets_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{_safe(ls.id)}.json"
    path.write_text(ls.model_dump_json())
    (d / f"{ls.id}.summary.json").write_text(summarize(ls).model_dump_json())
    return path


def load(ident: str, data_dir: Path | None = None) -> LabelSet | None:
    path = datasets_dir(data_dir) / f"{_safe(ident)}.json"
    return LabelSet.model_validate_json(path.read_text()) if path.is_file() else None


def list_sets(data_dir: Path | None = None) -> list[LabelSetSummary]:
    d = datasets_dir(data_dir)
    if not d.is_dir():
        return []
    rows = [LabelSetSummary.model_validate_json(p.read_text()) for p in d.glob("*.summary.json")]
    return sorted(rows, key=lambda r: r.created_at, reverse=True)
