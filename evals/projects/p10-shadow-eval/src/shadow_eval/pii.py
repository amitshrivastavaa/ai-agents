"""PII-safe mirroring.

The shadow agent needs the request text and its business context (tenant,
cart), so those are mirrored unchanged. Personal data — the acting user, their
e-mail address, the client IP — is never needed to grade a trajectory, so it
is dropped before anything is stored, and identifiers that must stay
joinable (the user, the session) are replaced by keyed pseudonyms.

Pseudonyms are HMAC-SHA256 under a key that is not stored with the data, so
a stored record cannot be reversed to a user by hashing candidate ids. Set
``EVALKIT_SHADOW_PII_KEY`` in production; without it a key is derived from the
experiment seed, which keeps offline runs reproducible.

Free text is scrubbed too: e-mail addresses, IPv4 addresses and phone numbers
are masked wherever they appear (request text, replies, tool outputs).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from shadow_eval.traffic import ShadowRequest

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_PHONE = re.compile(r"(?<![\w$])\+?\d[\d\s().\-]{8,}\d(?![\w.])")
# National Drug Codes (labeler-product-package, e.g. 00093-1048-01) identify a
# medicine, not a person; their digit run would otherwise read as a phone number.
_NDC = re.compile(r"\d{4,5}-\d{3,4}-\d{1,2}")

KEY_ENV = "EVALKIT_SHADOW_PII_KEY"


def scrub_text(text: str) -> str:
    """Mask e-mail addresses, IPv4 addresses and phone numbers in free text."""
    text = _EMAIL.sub("[email]", text)
    text = _IPV4.sub("[ip]", text)
    return _PHONE.sub(_mask_phone, text)


def _mask_phone(match: re.Match[str]) -> str:
    return match.group() if _NDC.fullmatch(match.group()) else "[phone]"


def scrub(value: Any) -> Any:
    """:func:`scrub_text` applied to every string inside a JSON-like value."""
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [scrub(v) for v in value]
    return value


class Pseudonymizer:
    """Keyed, non-reversible pseudonyms for identifiers that must stay joinable."""

    def __init__(self, key: bytes) -> None:
        if len(key) < 16:
            raise ValueError("pseudonymisation key must be at least 16 bytes")
        self._key = key

    @classmethod
    def from_env(cls, *, seed: int) -> Pseudonymizer:
        secret = os.environ.get(KEY_ENV)
        if secret:
            return cls(secret.encode())
        return cls(hashlib.sha256(f"shadow-eval-offline-key:{seed}".encode()).digest())

    @property
    def key_source(self) -> str:
        return "env" if os.environ.get(KEY_ENV) else "derived-from-seed"

    def __call__(self, kind: str, value: str | None) -> str | None:
        if value is None:
            return None
        digest = hmac.new(self._key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()
        return f"{kind}_{digest[:16]}"


class StoredRequest(BaseModel):
    """The PII-free view of a request that experiments persist."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str
    session_ref: str
    user_ref: str | None
    tenant_id: str
    timestamp: datetime
    text: str


def redact_request(request: ShadowRequest, pseudo: Pseudonymizer) -> StoredRequest:
    session_ref = pseudo("ses", request.session_id)
    assert session_ref is not None
    return StoredRequest(
        request_id=request.request_id,
        session_ref=session_ref,
        user_ref=pseudo("usr", request.user_id),
        tenant_id=request.tenant_id,
        timestamp=request.timestamp,
        text=scrub_text(request.text),
    )


PII_FIELDS = ("user_id", "user_email", "client_ip")


def pii_values(requests: list[ShadowRequest]) -> set[str]:
    """Every raw personal value in ``requests`` (used to prove none is stored)."""
    out: set[str] = set()
    for q in requests:
        for name in PII_FIELDS:
            v = getattr(q, name)
            if v:
                out.add(v)
    return out
