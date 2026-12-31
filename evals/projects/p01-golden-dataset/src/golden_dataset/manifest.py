"""The dataset manifest: everything needed to trust, reproduce and audit a build."""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime

from pydantic import Field

from evalkit.hashing import canonical_json
from evalkit.schemas import Contract
from golden_dataset.config import BuildConfig


class DuplicateGroup(Contract):
    kept: str
    dropped: list[str]
    similarity: float


class ReferenceHit(Contract):
    candidate: str
    stratum: str
    overlapping_ngrams: int
    total_ngrams: int


class ReferenceSource(Contract):
    path: str
    sha256: str


class ContaminationReport(Contract):
    candidates: int
    exact_duplicates: list[DuplicateGroup] = Field(default_factory=list)
    near_duplicates: list[DuplicateGroup] = Field(default_factory=list)
    references: list[ReferenceSource] = Field(default_factory=list)
    reference_ngrams: int = 0
    reference_hits: list[ReferenceHit] = Field(default_factory=list)
    canary: str
    canary_probes: list[dict[str, object]] = Field(default_factory=list)

    @property
    def dropped(self) -> int:
        return sum(len(g.dropped) for g in [*self.exact_duplicates, *self.near_duplicates]) + len(
            self.reference_hits
        )


class PIIReport(Contract):
    detected: dict[str, int]
    """PII spans found and replaced, by type (before scrubbing)."""
    cases_with_pii: int
    residual: dict[str, int]
    """PII spans still detectable after scrubbing — must be empty."""
    method: str = "typed placeholders; keyed HMAC-SHA256 identity within a case, no originals kept"


class Counts(Contract):
    total: int
    by_stratum: dict[str, int]
    by_split: dict[str, int]
    by_answer_type: dict[str, int]
    by_split_stratum: dict[str, dict[str, int]]


class LineageEntry(Contract):
    """A change applied on top of the generated build (e.g. an ingest of external cases)."""

    operation: str
    parent_version: str
    parent_fingerprint: str
    source: str
    source_sha256: str
    added: int
    rejected: int
    at: datetime


class DatasetManifest(Contract):
    name: str
    version: str
    description: str
    created_at: datetime
    generator_version: str
    config: BuildConfig
    config_hash: str
    fingerprint: str
    """Order-independent hash of every case's content (evalkit ``Dataset.fingerprint``)."""
    cases_sha256: str
    """SHA-256 of the exact bytes of ``cases.jsonl``."""
    counts: Counts
    allocation: dict[str, int]
    pii: PIIReport
    contamination: ContaminationReport
    lineage: list[LineageEntry] = Field(default_factory=list)
    """Empty for a pure build; otherwise the ingests applied since, oldest first."""
    signature: str | None = None
    """HMAC-SHA256 over the unsigned manifest, when a signing key is configured."""

    def signing_payload(self) -> bytes:
        return canonical_json(self.model_dump(mode="json", exclude={"signature"})).encode()

    def sign(self, key: bytes) -> DatasetManifest:
        sig = hmac.new(key, self.signing_payload(), hashlib.sha256).hexdigest()
        return self.model_copy(update={"signature": sig})

    def verify_signature(self, key: bytes) -> bool:
        if self.signature is None:
            return False
        expected = hmac.new(key, self.signing_payload(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, self.signature)
