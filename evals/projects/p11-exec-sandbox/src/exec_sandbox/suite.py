"""The task suite as an evalkit :class:`Dataset`.

Cases carry the prompt a model receives and, in ``_``-prefixed harness
context, what the grader needs: the reference and how answers are compared.
The expected answer is not a string to match: it names this project's
execution grader, which is the only thing that can say whether code is right.
"""

from __future__ import annotations

from evalkit.schemas.case import (
    AnswerType,
    Dataset,
    Difficulty,
    EvalCase,
    Expected,
    Provenance,
    Strata,
)
from exec_sandbox.candidates import ALL_TASKS, Task
from exec_sandbox.fixtures import SCHEMA_VERSION, stubs_digest
from exec_sandbox.python_exec import PyTask
from exec_sandbox.sql import SqlTask

DATASET_NAME = "exec-sandbox-suite"
DATASET_VERSION = "1.0.0"

_HARD = {
    "sql_tenant_spend_q1",
    "sql_top_orders_dense",
    "sql_running_spend",
    "sql_supplier_share",
    "py_allocate",
    "py_normalize_ndc",
    "py_budget_pick",
    "py_validate_po",
}


def _case(task: Task, provenance: Provenance) -> EvalCase:
    harness: dict[str, object] = {"_task_id": task.id, "_reference": task.reference.strip()}
    if isinstance(task, SqlTask):
        harness |= {"_ordered": task.ordered, "_digits": task.digits}
    elif isinstance(task, PyTask):
        harness |= {
            "_entry": task.entry,
            "_examples": [list(a) for a in task.examples],
            "_hidden": [list(a) for a in task.hidden],
        }
    return EvalCase(
        id=f"exec-sandbox:{task.id.replace('_', '-')}",
        input=task.prompt(),
        context={"language": task.kind, "title": task.title, **harness},
        expected=Expected(
            answer_type=AnswerType.STRUCTURED,
            answer={"grader": "exec-sandbox", "task_id": task.id, "verdict": "pass"},
            rubric=(
                "Run the answer in the exec-sandbox; it passes when every result equals the "
                "reference's on every warehouse variant (SQL) or every case (Python), and no "
                "sandbox violation was recorded."
            ),
        ),
        strata=Strata(
            category=f"code/{task.kind}",
            difficulty=Difficulty.HARD if task.id in _HARD else Difficulty.MEDIUM,
            tags=task.tags,
        ),
        provenance=provenance,
    )


def to_dataset() -> Dataset:
    provenance = Provenance(
        source=f"exec-sandbox:{SCHEMA_VERSION}",
        author="exec-sandbox",
        contamination_checked=False,
        notes=f"Fixtures derived from the procurement assistant stubs ({stubs_digest()[:12]}).",
    )
    return Dataset(
        name=DATASET_NAME,
        version=DATASET_VERSION,
        description=(
            "SQL questions over the procurement warehouse and Python procurement functions, "
            "graded by execution in a sandbox."
        ),
        cases=tuple(_case(t, provenance) for t in ALL_TASKS),
    )
