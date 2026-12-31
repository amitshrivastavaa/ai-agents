"""Export the API contract for the web UI.

Writes two generated files into ``apps/web/src/lib/api/generated``:

* ``openapi.json`` — the OpenAPI document; ``pnpm gen:types`` turns it into
  TypeScript types, so UI ↔ API drift is a compile error.
* ``projects.json`` — the project registry, so the UI can render navigation
  even when the API is offline, while ``evalkit.registry`` stays the only
  place projects are defined.

CI regenerates both and fails if the committed copies are stale.

Usage: ``uv run python -m evals_api.export_contract``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evalkit.config import Settings
from evalkit.registry import PROJECTS
from evals_api.main import create_app

OUT_DIR = Path(__file__).resolve().parents[3] / "web" / "src" / "lib" / "api" / "generated"


def _write(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = create_app(Settings(env="test", database_url="sqlite:///:memory:"))
    _write(OUT_DIR / "openapi.json", app.openapi())
    _write(OUT_DIR / "projects.json", [p.model_dump(mode="json") for p in PROJECTS])
    sys.stdout.write(f"wrote contract to {OUT_DIR}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
