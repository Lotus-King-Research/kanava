"""Portable completed-work input. Paths name retained objects, never host files."""

from typing import Annotated, Literal

from pydantic import Field

from .contracts import Hash, Identity, Model


class PackageFile(Model):
    path: str
    sha256: Hash
    data: str  # strict base64 of the original bytes


class PackagePolicy(Model):
    name: str
    revision: str
    glossary: str
    standard: str
    context: list[str]


class PackageManifest(Model):
    model_config = {"serialize_by_alias": True}
    package_schema: Literal["kanava-completed/1"] = Field(alias="schema")
    profile: Literal["paired-text/2"]
    adapter: Literal["blazing-v1", "tashi-v1", "pearls-v1", "root-v1"] = Field(
        default="blazing-v1", exclude_if=lambda v: v == "blazing-v1"
    )
    local_context: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    title: Annotated[str, Field(min_length=1)]
    source_revision: str
    source: str
    translation: str
    plan: str
    golden: str
    coverage: str
    notes: str
    note_document: str
    historical_notes: list[str]
    source_layers: str
    supplements: str
    evidence: list[str]
    pair_ids: Annotated[list[str], Field(min_length=1, max_length=10000)]
    policy: PackagePolicy


class CompletedPackage(Model):
    manifest: PackageManifest
    files: Annotated[list[PackageFile], Field(min_length=1, max_length=5000)]


class CompletedImport(Model):
    operation_id: Identity
    package: CompletedPackage


class ImportedAcceptanceStart(Model):
    """Align and accept an imported English edition without changing its text."""

    operation_id: Identity
    # Passages per alignment model call; a batch is also split when its exact context is too large.
    batch_size: Annotated[int, Field(ge=1, le=40)] = 8
    # Concurrent alignment calls, like a translation run's parallel passages.
    parallel: Annotated[int, Field(ge=1, le=4)] = 2
