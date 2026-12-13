"""Locate, load and verify built datasets.

A dataset lives in ``<root>/<name>/<version>/{cases.jsonl,manifest.json}``.
Two roots are searched, in order:

1. ``<data_dir>/datasets`` — builds and ingests made on this machine;
2. the package's own ``data/`` directory — the committed, reviewed release.

Every load verifies integrity: the SHA-256 of ``cases.jsonl`` and the
content fingerprint must match the manifest, and when a signing key is
configured the manifest signature must verify.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from evalkit.schemas import Dataset, EvalCase
from golden_dataset.builder import CASES_FILE, MANIFEST_FILE
from golden_dataset.manifest import DatasetManifest

PACKAGED_ROOT = Path(__file__).parent / "data"


class DatasetNotFoundError(LookupError):
    pass


class IntegrityError(ValueError):
    """The files on disk do not match their manifest."""


@dataclass(frozen=True)
class DatasetRef:
    name: str
    version: str
    path: Path
    packaged: bool


@dataclass(frozen=True)
class LoadedDataset:
    ref: DatasetRef
    dataset: Dataset
    manifest: DatasetManifest
    signature_verified: bool | None
    """True/False when a signing key is configured, None otherwise."""


def _version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


class DatasetRepository:
    def __init__(
        self,
        data_dir: Path | None,
        *,
        signing_key: bytes | None = None,
        include_packaged: bool = True,
    ) -> None:
        self.roots: list[tuple[Path, bool]] = []
        if data_dir is not None:
            self.roots.append((data_dir / "datasets", False))
        if include_packaged:
            self.roots.append((PACKAGED_ROOT, True))
        self.signing_key = signing_key

    @property
    def local_root(self) -> Path:
        for root, packaged in self.roots:
            if not packaged:
                return root
        raise RuntimeError("repository has no writable root")

    def list(self) -> list[DatasetRef]:
        seen: dict[tuple[str, str], DatasetRef] = {}
        for root, packaged in self.roots:
            if not root.is_dir():
                continue
            for manifest in sorted(root.glob(f"*/*/{MANIFEST_FILE}")):
                version_dir = manifest.parent
                key = (version_dir.parent.name, version_dir.name)
                # Earlier roots shadow later ones (a local rebuild overrides the release).
                seen.setdefault(key, DatasetRef(key[0], key[1], version_dir, packaged))
        return sorted(seen.values(), key=lambda r: (r.name, _version_key(r.version)))

    def resolve(self, name: str, version: str | None = None) -> DatasetRef:
        refs = [r for r in self.list() if r.name == name]
        if version is not None:
            refs = [r for r in refs if r.version == version]
        if not refs:
            what = f"{name}@{version}" if version else name
            raise DatasetNotFoundError(
                f"dataset {what!r} not found in {[str(r) for r, _ in self.roots]}"
            )
        return refs[-1]

    def load(self, name: str, version: str | None = None) -> LoadedDataset:
        ref = self.resolve(name, version)
        return load_dir(ref, signing_key=self.signing_key)


def read_manifest(path: Path) -> DatasetManifest:
    return DatasetManifest.model_validate_json((path / MANIFEST_FILE).read_bytes())


def load_dir(ref: DatasetRef, *, signing_key: bytes | None = None) -> LoadedDataset:
    manifest = read_manifest(ref.path)
    raw = (ref.path / CASES_FILE).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != manifest.cases_sha256:
        raise IntegrityError(
            f"{ref.path / CASES_FILE}: sha256 {digest} != manifest {manifest.cases_sha256}"
        )
    cases = [EvalCase.model_validate(json.loads(line)) for line in raw.splitlines() if line]
    dataset = Dataset(
        name=manifest.name,
        version=manifest.version,
        description=manifest.description,
        cases=cases,
        created_at=manifest.created_at,
    )
    if dataset.fingerprint != manifest.fingerprint:
        raise IntegrityError(
            f"fingerprint {dataset.fingerprint} != manifest {manifest.fingerprint}"
        )
    verified: bool | None = None
    if signing_key is not None and manifest.signature is not None:
        verified = manifest.verify_signature(signing_key)
        if not verified:
            raise IntegrityError(f"{ref.path / MANIFEST_FILE}: signature does not verify")
    return LoadedDataset(ref=ref, dataset=dataset, manifest=manifest, signature_verified=verified)
