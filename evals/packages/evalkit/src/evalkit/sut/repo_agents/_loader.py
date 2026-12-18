"""Locate and import this repository's agents (the systems under test).

The procurement agents live outside the eval workspace (``<repo>/agents`` and
``<repo>/lib``) and are not installable distributions. The loader finds that
checkout — ``EVALKIT_AGENTS_ROOT`` or, by default, the nearest ancestor of
the workspace that contains both packages — and imports from it, verifying
that the modules really resolve inside that checkout so an unrelated
installed package called ``lib`` can never be evaluated by mistake.
"""

from __future__ import annotations

import hashlib
import importlib
import sys
from functools import cache
from pathlib import Path
from types import ModuleType

from evalkit.config import get_settings


class AgentsNotFoundError(RuntimeError):
    pass


def _is_agents_root(path: Path) -> bool:
    return (path / "agents" / "__init__.py").is_file() and (path / "lib" / "llm.py").is_file()


@cache
def agents_root() -> Path:
    configured = get_settings().agents_root
    if configured is not None:
        root = configured.expanduser().resolve()
        if not _is_agents_root(root):
            raise AgentsNotFoundError(
                f"EVALKIT_AGENTS_ROOT={root} does not contain agents/ and lib/llm.py"
            )
        return root
    for start in (Path(__file__).resolve(), Path.cwd().resolve()):
        for parent in (start, *start.parents):
            if _is_agents_root(parent):
                return parent
    raise AgentsNotFoundError(
        "could not find the repository's agents/ and lib/ packages; set EVALKIT_AGENTS_ROOT"
    )


_VERIFIED: dict[str, tuple[Path, ModuleType]] = {}
"""Modules already checked to resolve inside a checkout (hot path: adapters import per run)."""


def import_agent_module(dotted: str) -> ModuleType:
    """Import ``agents.*`` / ``lib.*`` from the agents checkout."""
    if not dotted.startswith(("agents.", "lib.")) and dotted not in {"agents", "lib"}:
        raise ValueError(f"not a repository agent module: {dotted!r}")
    root = agents_root()
    cached = _VERIFIED.get(dotted)
    if cached is not None and cached[0] == root and sys.modules.get(dotted) is cached[1]:
        return cached[1]
    if str(root) not in sys.path:
        sys.path.append(str(root))
    module = importlib.import_module(dotted)
    origin = Path(getattr(module, "__file__", "") or "").resolve()
    if root not in origin.parents:
        raise AgentsNotFoundError(
            f"{dotted} resolved to {origin}, outside the agents checkout {root}; "
            "another installed package shadows it"
        )
    _VERIFIED[dotted] = (root, module)
    return module


def source_digest(*relative_paths: str) -> str:
    """Content hash of agent source files: a version id that changes when the agent does."""
    root = agents_root()
    digest = hashlib.sha256()
    for rel in sorted(relative_paths):
        digest.update(rel.encode())
        digest.update(b"\0")
        digest.update((root / rel).read_bytes())
    return digest.hexdigest()[:12]
