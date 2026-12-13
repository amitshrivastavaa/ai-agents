"""Base model shared by every persisted contract."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict


def utcnow() -> datetime:
    return datetime.now(UTC)


class Contract(BaseModel):
    """Strict, immutable base for data contracts.

    * ``extra="forbid"`` — unknown fields are a bug, not data.
    * ``frozen=True``    — artefacts are values; derive new ones with
      ``model_copy(update=...)`` instead of mutating in place.
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=False,
        validate_default=True,
        use_enum_values=False,
    )
