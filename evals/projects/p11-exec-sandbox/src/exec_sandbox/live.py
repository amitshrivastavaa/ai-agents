"""Answers from a live model.

Each task's prompt goes to the model through evalkit's provider layer; the
code it returns is graded exactly like a pool candidate. Live answers carry
no expected verdict: nobody has labelled them.

Nothing in this project reports a live result unless a run was actually made
with a configured key; without one, :func:`live_answers` raises before any
request is sent.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence

from evalkit.config import get_settings
from evalkit.providers import CompletionRequest, LLMProvider, provider_for_model
from exec_sandbox.candidates import Candidate, Task, _cid

_FENCE = re.compile(r"```(?:[a-zA-Z0-9_+-]*)\n(.*?)```", re.DOTALL)
SYSTEM = (
    "You write code that is executed and checked against hidden tests. Answer with a single "
    "fenced code block and nothing else."
)


class LiveUnavailable(RuntimeError):  # noqa: N818 - reads better at the call site
    pass


def extract_code(text: str) -> str:
    """The first fenced block, or the whole reply when there is none."""
    m = _FENCE.search(text)
    return (m.group(1) if m else text).strip() + "\n"


def check_live(model: str) -> None:
    if model.startswith("claude-") and get_settings().anthropic_api_key is None:
        raise LiveUnavailable(
            "ANTHROPIC_API_KEY is not set; live runs need it. Scripted profiles run offline."
        )


async def _ask(provider: LLMProvider, model: str, task: Task, sem: asyncio.Semaphore) -> Candidate:
    async with sem:
        resp = await provider.complete(
            CompletionRequest.simple(
                model,
                task.prompt(),
                system=SYSTEM,
                max_tokens=4000,
                metadata={"project": "exec-sandbox", "task": task.id},
            )
        )
    code = extract_code(resp.text)
    return Candidate(
        id=_cid(task.id, f"live:{model}", code),
        task_id=task.id,
        kind=task.kind,
        source="live",
        label=f"live:{resp.model}",
        code=code,
        expected=None,
        note="refused" if resp.refused else f"{resp.usage.output_tokens} output tokens",
    )


def live_answers(
    model: str,
    tasks: Sequence[Task],
    provider: LLMProvider | None = None,
    concurrency: int = 4,
) -> list[Candidate]:
    """One model answer per task. ``provider`` is for tests (a FakeProvider)."""
    if provider is None:
        check_live(model)
        provider = provider_for_model(model)

    async def main() -> list[Candidate]:
        sem = asyncio.Semaphore(concurrency)
        try:
            return list(await asyncio.gather(*(_ask(provider, model, t, sem) for t in tasks)))
        finally:
            await provider.aclose()

    return asyncio.run(main())
