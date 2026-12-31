"""One isolated environment per framework version (PREREGISTRATION.md §1).

Each version gets its own virtual environment with Python 3.12, built by ``uv``.
Packages resolve with ``--exclude-newer`` at the snapshot date, so a rebuild next year
installs the same ``langgraph`` and ``langchain-core`` releases as today. The resolved
package list is recorded and compared on every reuse.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from pydantic import Field

from evalkit.schemas import Contract

FRAMEWORK = "langchain"
VERSIONS: tuple[str, ...] = ("1.0.0", "1.2.0", "1.4.0", "1.6.0", "1.7.1")
PRIMARY_VERSION = "1.7.1"
SNAPSHOT = "2026-12-22T00:00:00Z"
PYTHON = "3.12"


class EnvSpec(Contract):
    key: str
    """How results name the environment: the version, plus ``@release`` for a deviation."""
    version: str
    snapshot: str
    preregistered: bool
    note: str = ""


ENVIRONMENTS: tuple[EnvSpec, ...] = (
    *(EnvSpec(key=v, version=v, snapshot=SNAPSHOT, preregistered=True) for v in VERSIONS),
    EnvSpec(
        key="1.2.0@release",
        version="1.2.0",
        snapshot="2025-12-16T00:00:00Z",
        preregistered=False,
        note=(
            "Deviation: at the pre-registered snapshot, langchain 1.2.0 resolves to "
            "langgraph 1.0.10 with langgraph-prebuilt 1.0.13, which imports "
            "langgraph.runtime.ExecutionInfo that 1.0.10 lacks, so the package cannot be "
            "imported. This environment resolves at 1.2.0's release date instead."
        ),
    ),
)
ENV_KEYS: tuple[str, ...] = tuple(e.key for e in ENVIRONMENTS)


def env_spec(key: str) -> EnvSpec:
    for e in ENVIRONMENTS:
        if e.key == key:
            return e
    raise KeyError(f"unknown environment {key!r}; known: {', '.join(ENV_KEYS)}")


class EnvBuildError(RuntimeError):
    """An environment could not be built or used."""


class EnvInfo(Contract):
    key: str
    version: str
    python: str
    snapshot: str
    packages: dict[str, str] = Field(default_factory=dict)
    """Resolved distributions, ``name -> version`` (from ``uv pip freeze``)."""

    def key_versions(self) -> dict[str, str | None]:
        return {
            k: self.packages.get(k)
            for k in ("langchain", "langgraph", "langchain-core", "langgraph-checkpoint")
        }


def envs_dir(data_dir: Path) -> Path:
    return data_dir / "framework-teardown" / "envs"


def _uv() -> str:
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        raise EnvBuildError("uv is required to build the framework environments")
    return uv


def _python(path: Path) -> Path:
    return path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _freeze(uv: str, python: Path) -> dict[str, str]:
    out = subprocess.run(  # noqa: S603 - fixed argv (uv), no shell
        [uv, "pip", "freeze", "--python", str(python)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    packages: dict[str, str] = {}
    for line in out.splitlines():
        if "==" in line:
            name, _, ver = line.partition("==")
            packages[name.strip().lower().replace("_", "-")] = ver.strip()
    return packages


def env_path(data_dir: Path, key: str) -> Path:
    return envs_dir(data_dir) / f"{FRAMEWORK}-{key.replace('@', '-at-')}"


def ensure_env(key: str, data_dir: Path, *, rebuild: bool = False) -> EnvInfo:
    """Build (or reuse) the environment named ``key`` (see :data:`ENVIRONMENTS`)."""
    try:
        spec = env_spec(key)
    except KeyError as e:
        raise EnvBuildError(str(e)) from None
    version = spec.version
    path = env_path(data_dir, key)
    marker = path / "teardown-env.json"
    if not rebuild and marker.exists() and _python(path).exists():
        return EnvInfo.model_validate_json(marker.read_text())
    uv = _uv()
    if path.exists():
        shutil.rmtree(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    steps = [
        [uv, "venv", "--quiet", "--python", PYTHON, str(path)],
        [
            uv,
            "pip",
            "install",
            "--quiet",
            "--python",
            str(_python(path)),
            "--exclude-newer",
            spec.snapshot,
            f"{FRAMEWORK}=={version}",
        ],
    ]
    for cmd in steps:
        done = subprocess.run(cmd, capture_output=True, text=True)  # noqa: S603 - fixed argv
        if done.returncode != 0:
            raise EnvBuildError(
                f"building the {FRAMEWORK} {version} environment failed: "
                f"{' '.join(cmd[:3])} …\n{done.stderr[-2000:]}"
            )
    info = EnvInfo(
        key=key,
        version=version,
        python=str(_python(path)),
        snapshot=spec.snapshot,
        packages=_freeze(uv, _python(path)),
    )
    if info.packages.get(FRAMEWORK) != version:
        raise EnvBuildError(f"expected {FRAMEWORK}=={version}, got {info.packages.get(FRAMEWORK)}")
    marker.write_text(info.model_dump_json(indent=2))
    return info


def list_envs(data_dir: Path) -> list[EnvInfo]:
    out: list[EnvInfo] = []
    for e in ENVIRONMENTS:
        marker = env_path(data_dir, e.key) / "teardown-env.json"
        if marker.exists():
            out.append(EnvInfo.model_validate(json.loads(marker.read_text())))
    return out
