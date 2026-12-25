"""Shared source, snapshot and profile access. No mutable defaults are validation authority."""

from __future__ import annotations

import sqlite3

from .contracts import (
    CharacterProfile,
    ExecutionProfile,
    Manifest,
    Segment,
    TextVersion,
    TokenSnapshot,
    TranslationEdition,
)
from .errors import fail
from .integrity import character_profile, digest, json_bytes, validate_manifest, validate_tokens
from .storage import Repository, identity, now

VALIDATOR = {"schema_version": 1, "profile_id": "kanava-integrity-1", "offset_unit": "unicode-scalar"}
SEGMENTATION = {
    "schema_version": 1,
    "profile_id": "kanava-segmentation-1",
    "authority": "ai",
    "rules": [
        "standalone headings",
        "list membership",
        "logical verse lines",
        "independent predicate clauses",
        "retain auxiliaries/dependent material",
        "retain fragments",
        "uncertain: preserve larger span",
    ],
}
SOURCE_TOKENIZER = {
    "schema_version": 1,
    "profile_id": "tibetan-word-ai-1",
    "language": "bo",
    "rule": "Group Tibetan syllables into words; preserve exact scalar slices and all punctuation.",
}
TARGET_TOKENIZER = {
    "schema_version": 1,
    "profile_id": "unicode-script-1",
    "implementation": "kanava.integrity.target_tokens",
    "algorithm": "CJK graphemes; other Unicode words with internal apostrophe/hyphen; whitespace; graphemes",
    "languages": "Explicit language binding per instance; Unicode script rules, no English stemming",
    "regex_version": __import__('regex').__version__,
}


class Workspace:
    def __init__(self, repository: Repository):
        self.repo = repository
        with repository.transaction() as db:
            self.character_ref = repository.artifact(db, character_profile())
            self.validator_ref = repository.artifact(db, VALIDATOR)
            self.segmentation_ref = repository.artifact(db, SEGMENTATION)
            self.source_tokenizer_ref = repository.artifact(db, SOURCE_TOKENIZER)
            from .phonetics import retain_profiles

            self.kvp_ref, upstream_lkt, self.phonetic_ref = retain_profiles(repository, db)
            self.phonetic_profiles = {self.kvp_ref, upstream_lkt, self.phonetic_ref}

    def execution_profile_matches(
        self, db, requested_ref: str, actual_ref: str, request_id: str | None = None
    ) -> bool:
        if requested_ref == actual_ref:
            return True
        # A queued request can launch after its role changes. Only trust a recorded
        # dispatch for this request and this exact pair of profiles, even after a restart.
        if (
            request_id
            and db.execute(
                (
                    "SELECT 1 FROM events e JOIN artifacts a ON a.hash=e.artifact_ref\n"
                    "            WHERE e.entity_id=? AND e.kind='execution.routed'\n"
                    "              AND json_extract(a.content,'$.requested_ref')=? AND "
                    "json_extract(a.content,'$.profile_ref')=?"
                ),
                (request_id, requested_ref, actual_ref),
            ).fetchone()
        ):
            return True
        requested = self.repo.document(db, requested_ref)
        # Only the legacy model and reasoning may upgrade; all other settings stay pinned.
        if requested.get("transport") in {"gemini", "antigravity"}:
            return False
        current = ExecutionProfile.from_retained(requested)
        return (requested.get("model"), requested.get("reasoning")) != (
            current.model,
            current.reasoning,
        ) and actual_ref == digest(json_bytes(current))

    def character(self, db, ref=None) -> CharacterProfile:
        return CharacterProfile.model_validate_json(self.repo.content(db, ref or self.character_ref))

    def target_profile(self, db, language: str) -> str:
        return self.repo.artifact(db, {**TARGET_TOKENIZER, "target_language": language})

    def edition(self, db, edition_id: str) -> TranslationEdition:
        return self.repo.entity(db, edition_id, TranslationEdition, "translation_edition")[0]

    def latest_edition(self, db, edition_id: str) -> TranslationEdition:
        """The edition, or the one that has taken its place since passages were split or merged."""
        edition = self.edition(db, edition_id)
        while edition.continued_by:
            edition = self.edition(db, edition.continued_by)
        return edition

    def working_edition(self, db, edition_id: str) -> TranslationEdition:
        """An edition a request is about to change, or to have something done for: not one that another has
        taken the place of (passage_changes.py)."""
        latest = self.latest_edition(db, edition_id)
        if latest.translation_edition_id != edition_id:
            fail(
                "EDITION_CONTINUED",
                "Passages were split or merged since this edition was opened. It goes on as "
                f"{latest.translation_edition_id}.",
            )
        return latest

    def version(self, db, version_id: str) -> TextVersion:
        v = self.repo.load(db, version_id, TextVersion, "text_version")
        artifact = self.repo.load(db, v.source_artifact_id, kind="source_artifact")
        if (
            v.source_sha256 != digest(v.source_text)
            or artifact["original_sha256"] != v.source_sha256
            or self.repo.content(db, artifact["original_bytes_ref"]) != v.source_text.encode()
        ):
            fail("INTEGRITY_CHECK_FAILED", "Canonical text differs from its original source artifact.", 500)
        return v

    def manifest(self, db, version_id: str) -> tuple[Manifest, str]:
        row = db.execute(
            "SELECT record_id,artifact_ref FROM manifests WHERE text_version_id=?", (version_id,)
        ).fetchone()
        if not row:
            fail("MANIFEST_MISSING", "This text has not been divided into passages yet.", 409)
        manifest = self.repo.load(db, row[0], Manifest, "manifest")
        if self.repo.reference(db, row[0]) != row[1]:
            fail("INTEGRITY_CHECK_FAILED", "Manifest projection differs from retained artifact.", 500)
        return manifest, row[1]

    def segment(self, db, version_id: str, segment_id: int) -> Segment:
        row = db.execute(
            "SELECT data FROM segments WHERE text_version_id=? AND segment_id=?", (version_id, segment_id)
        ).fetchone()
        if not row:
            fail("PASSAGE_NOT_FOUND", "The requested passage does not exist.", 404)
        return Segment.model_validate_json(row[0])

    def freeze(self, db: sqlite3.Connection, manifest: Manifest) -> str:
        version = self.version(db, manifest.text_version_id)
        validate_manifest(version, manifest)
        for ref in (manifest.segmentation_profile_ref, manifest.provenance_ref):
            self.repo.content(db, ref)
        existing = db.execute(
            "SELECT artifact_ref FROM manifests WHERE text_version_id=?", (manifest.text_version_id,)
        ).fetchone()
        if existing:
            if existing[0] == digest(json_bytes(manifest)):
                return existing[0]
            fail(
                "BOUNDARY_FROZEN",
                (
                    "Accepted passage boundaries cannot change. To change them, edit the Tibetan in a new "
                    "source edition."
                ),
                409,
            )
        record_id = identity("manifest_")
        ref = self.repo.record(db, record_id, "manifest", manifest)
        db.execute(
            "INSERT INTO manifests VALUES(?,?,?,?)",
            (manifest.text_version_id, record_id, ref, len(manifest.segments)),
        )
        db.executemany(
            "INSERT INTO segments VALUES(?,?,?,?)",
            [
                (s.text_version_id, s.segment_id, s.source_text, json_bytes(s).decode())
                for s in manifest.segments
            ],
        )
        self.repo.event(db, manifest.text_version_id, "segmentation.accepted", {"manifest_ref": ref})
        return ref

    def manifest_ref(self, db, version_id: str) -> str:
        """The frozen manifest's hash, checked against its retained record without parsing every passage."""
        row = db.execute(
            "SELECT record_id,artifact_ref FROM manifests WHERE text_version_id=?", (version_id,)
        ).fetchone()
        if not row:
            fail("MANIFEST_MISSING", "This text has not been divided into passages yet.", 409)
        if self.repo.reference(db, row[0]) != row[1]:
            fail("INTEGRITY_CHECK_FAILED", "Manifest projection differs from retained artifact.", 500)
        return row[1]

    def snapshot(self, db, snapshot: TokenSnapshot, text: str) -> str:
        # Only the binding hash is needed here; a long text's manifest is not reparsed for every passage.
        manifest_ref = self.manifest_ref(db, snapshot.text_version_id)
        segment = self.segment(db, snapshot.text_version_id, snapshot.segment_id)
        if snapshot.manifest_hash != manifest_ref or snapshot.text_sha256 != digest(text):
            fail("TOKEN_SNAPSHOT_INVALID", "Snapshot source binding or text hash is incorrect.")
        if snapshot.side == "source" and (
            text != segment.source_text or snapshot.language != "bo" or snapshot.provider == "unicode"
        ):
            fail("TOKEN_SNAPSHOT_INVALID", "Source tokens must describe the exact Tibetan passage.")
        validate_tokens(text, snapshot.tokens, self.character(db, snapshot.character_profile_ref))
        for ref in (snapshot.profile_ref, snapshot.provenance_ref):
            self.repo.content(db, ref)
        ref = self.repo.record(db, snapshot.token_snapshot_id, "token_snapshot", snapshot)
        db.execute(
            "INSERT OR IGNORE INTO token_index VALUES(?,?,?,?,?,?)",
            (
                snapshot.token_snapshot_id,
                snapshot.text_version_id,
                snapshot.segment_id,
                snapshot.side,
                snapshot.text_sha256,
                snapshot.created_at,
            ),
        )
        return ref

    def load_snapshot(
        self, db, snapshot_id: str, version_id: str, segment_id: int, side: str
    ) -> TokenSnapshot:
        snapshot = self.repo.load(db, snapshot_id, TokenSnapshot, "token_snapshot")
        if (snapshot.text_version_id, snapshot.segment_id, snapshot.side) != (version_id, segment_id, side):
            fail(
                "TOKEN_SNAPSHOT_INVALID",
                "The token snapshot belongs to a different source, passage, or side.",
            )
        return snapshot

    def latest_source_snapshot(self, db, version_id: str, segment_id: int) -> TokenSnapshot | None:
        selection, _ = self.repo.setting(db, version_id, f"source_tokens:{segment_id}", None)
        if selection:
            return self.load_snapshot(db, selection["snapshot_id"], version_id, segment_id, "source")
        row = db.execute(
            (
                "SELECT id FROM token_index WHERE text_version_id=? AND segment_id=? AND side='source' ORDER "
                "BY rowid DESC LIMIT 1"
            ),
            (version_id, segment_id),
        ).fetchone()
        return self.load_snapshot(db, row[0], version_id, segment_id, "source") if row else None

    def audit(self, db, entity_id: str, kind: str, payload: dict):
        return self.repo.event(db, entity_id, kind, {"created_at": now(), **payload})

    def head(self, db, edition_id: str, segment_id: int):
        row = db.execute(
            "SELECT record_id FROM heads WHERE edition_id=? AND segment_id=?", (edition_id, segment_id)
        ).fetchone()
        return self.repo.load(db, row[0], kind="pair_revision") if row else None

    def draft(self, db, edition_id: str, segment_id: int):
        row = db.execute(
            "SELECT record_id,data FROM drafts WHERE edition_id=? AND segment_id=?", (edition_id, segment_id)
        ).fetchone()
        if row:
            value = self.repo.load(db, row[0], kind="draft")
            if json_bytes(value).decode() != row[1]:
                fail("INTEGRITY_CHECK_FAILED", "Draft projection differs from its retained record.", 500)
            return value
        return None
