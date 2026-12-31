"""Runtime settings, loaded from environment variables (prefix ``EVALKIT_``).

Secrets (provider API keys) are read from their conventional, provider-owned
variable names (``ANTHROPIC_API_KEY``, ``OPENAI_API_KEY``, ``GOOGLE_API_KEY``)
so the same environment works for the SDKs directly. They are held as
:class:`pydantic.SecretStr` and never logged.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_workspace_root() -> Path:
    """The uv workspace root when running from a checkout, else the CWD.

    Installed (non-editable) packages live in site-packages, where walking up
    finds no workspace; deployments set ``EVALKIT_DATA_DIR`` explicitly.
    """
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "pyproject.toml"
        if candidate.is_file() and "[tool.uv.workspace]" in candidate.read_text("utf-8"):
            return parent
    return Path.cwd()


_WORKSPACE_ROOT = _find_workspace_root()


class Settings(BaseSettings):
    """Platform-wide configuration."""

    model_config = SettingsConfigDict(
        env_prefix="EVALKIT_",
        env_file=(_WORKSPACE_ROOT / ".env",),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["dev", "test", "ci", "prod"] = "dev"
    log_level: str = "INFO"
    log_format: Literal["console", "json"] = "console"

    data_dir: Path = Field(default=_WORKSPACE_ROOT / "data")
    database_url: str | None = Field(
        default=None,
        description="SQLAlchemy URL. Defaults to a SQLite file under data_dir.",
    )

    default_model: str = "claude-opus-5-5"
    """Default model for agents and judges unless a project overrides it."""

    global_seed: int = 20_260_101
    """Root seed. Every stochastic component derives its RNG from this so
    runs are reproducible end to end."""

    anthropic_api_key: SecretStr | None = Field(default=None, alias="ANTHROPIC_API_KEY")
    openai_api_key: SecretStr | None = Field(default=None, alias="OPENAI_API_KEY")
    google_api_key: SecretStr | None = Field(default=None, alias="GOOGLE_API_KEY")

    signing_key: SecretStr | None = Field(
        default=None,
        description="HMAC key for signing artefact manifests (datasets, baselines). "
        "When unset, manifests carry a SHA-256 integrity digest but no signature.",
    )

    agents_root: Path | None = Field(
        default=None,
        description="Checkout containing the repository's `agents/` and `lib/` packages (the "
        "systems under test). Discovered from the workspace when unset.",
    )

    expose_holdout: bool = Field(
        default=False,
        description="Serve holdout-split case contents over the API. Off by default: a "
        "holdout that people can browse stops being a holdout.",
    )

    api_cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.data_dir / 'evalkit.db'}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton. Call ``get_settings.cache_clear()`` in tests."""
    return Settings()
