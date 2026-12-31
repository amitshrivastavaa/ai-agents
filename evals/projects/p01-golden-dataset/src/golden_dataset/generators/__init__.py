"""Case generators, one per category. Order here is the canonical category order."""

from golden_dataset.generators.base import GENERATOR_VERSION, GeneratedCase, Generator
from golden_dataset.generators.compliance import ComplianceGenerator
from golden_dataset.generators.dosage import DosageGenerator
from golden_dataset.generators.ndc import NDCGenerator
from golden_dataset.generators.po_extraction import POExtractionGenerator
from golden_dataset.generators.spend import SpendGenerator

GENERATORS: dict[str, Generator] = {
    g.category: g
    for g in (
        ComplianceGenerator(),
        DosageGenerator(),
        NDCGenerator(),
        POExtractionGenerator(),
        SpendGenerator(),
    )
}

__all__ = ["GENERATORS", "GENERATOR_VERSION", "GeneratedCase", "Generator"]
