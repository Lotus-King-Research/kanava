import pytest
from pydantic import ValidationError

from kanava.contracts import (
    AlignmentGroup,
    Manifest,
    ProposedAlignment,
    SegmentProposal,
    SourcePart,
    Span,
    TextVersion,
)
from kanava.errors import KanavaError
from kanava.integrity import (
    canonical_alignment,
    character_profile,
    digest,
    materialize_segments,
    strict_text,
    target_tokens,
    tokens_from_chunks,
    validate_alignment,
    validate_manifest,
    validate_tokens,
)


def version(text):
    return TextVersion(
        text_version_id="text1",
        parent_text_version_id=None,
        version_reason="import",
        source_artifact_id="src1",
        source_text=text,
        source_sha256=digest(text),
        created_at="2026-09-14T00:00:00Z",
    )


def proposal(text):
    return SegmentProposal(
        text=text,
        type="prose",
        formatting="body",
        list_item_id=None,
        boundary_uncertain=False,
        boundary_reason=None,
    )


def manifest(text, chunks):
    v = version(text)
    segments, parts = materialize_segments(v, [proposal(c) for c in chunks])
    return v, Manifest(
        text_version_id=v.text_version_id,
        source_sha256=v.source_sha256,
        segmentation_profile_ref="1" * 64,
        provenance_ref="2" * 64,
        segments=segments,
        source_parts=parts,
        created_at=v.created_at,
    )


def group(left, right, kind="lexical", reason=None, **kwargs):
    return AlignmentGroup(
        source_token_ids=left,
        target_token_ids=right,
        kind=kind,
        reason=reason,
        transliteration_tag=kwargs.get("tag"),
        transliteration_profile_ref=kwargs.get("profile"),
    )


def test_identity_partition_scalar_offsets_and_duplicate_text():
    text = "\ufeff\r\nབོད་ e\u0301 😃\r\nབོད་\u00a0"
    v, m = manifest(text, ["བོད་ e\u0301 😃", "བོད་"])
    assert validate_manifest(v, m) == []
    assert m.segments[0].source_start == 3
    assert m.segments[0].source_end == 12
    assert b"".join(text[p.source_start : p.source_end].encode() for p in m.source_parts) == text.encode()


@pytest.mark.parametrize("raw", [b"\xff", b"\xc0\x80", "\ud800"])
def test_invalid_utf8_is_rejected(raw):
    with pytest.raises(KanavaError, match="invalid UTF-8"):
        strict_text(raw)


def test_content_cannot_be_hidden_in_separator():
    v, m = manifest("one; two", ["one;", "two"])
    altered = m.model_copy(deep=True)
    altered.segments[0].source_text = "one"
    altered.segments[0].source_end = 3
    altered.segments[0].source_sha256 = digest("one")
    altered.source_parts[0].source_end = 3
    altered.source_parts[1] = SourcePart(kind="separator", source_start=3, source_end=5, segment_id=None)
    with pytest.raises(KanavaError) as e:
        validate_manifest(v, altered)
    assert any(d.code == "SEPARATOR_CONTENT" for d in e.value.diagnostics)


@pytest.mark.parametrize("text,chunks", [("one two", ["two"]), ("one two", ["one"]), ("e\u0301", ["é"])])
def test_proposals_cannot_omit_or_normalize_source(text, chunks):
    with pytest.raises(KanavaError):
        manifest(text, chunks)


def test_false_boundary_uncertainty_requires_null_reason():
    v, m = manifest("a", ["a"])
    m.segments[0].boundary_reason = ""
    with pytest.raises(KanavaError):
        validate_manifest(v, m)


def test_target_tokenizer_cjk_mixed_scripts_graphemes_and_contractions():
    text = "don't re-enterabc中文かな 🙂e\u0301"
    tokens = target_tokens(text, "ja", character_profile())
    assert [t.text for t in tokens] == [
        "don't",
        " ",
        "re-enterabc",
        "中",
        "文",
        "か",
        "な",
        " ",
        "🙂",
        "e\u0301",
    ]
    assert tokens[-1].end == len(text)
    assert validate_tokens(text, tokens, character_profile()) == []


def test_source_tokenizer_only_fills_whitespace():
    tokens = tokens_from_chunks(" བོད་ ཡིག། ", ["བོད་", "ཡིག", "།"], character_profile())
    assert "".join(t.text for t in tokens) == " བོད་ ཡིག། "
    assert tokens[-2].kind == "punctuation"
    with pytest.raises(KanavaError):
        tokens_from_chunks("a; b", ["a", "b"], character_profile())


def test_source_tokenizer_reports_corrupted_nbsp_and_restores_exact_whitespace():
    text = "སྟོང་ཉིད་ཆོས་སྐུ་ཞེས་བྱ་བ།\u00a0།\r\nབླ་མ་"
    chunks = ["སྟོང་ཉིད་", "ཆོས་སྐུ་", "ཞེས་", "བྱ་བ", "།", "\x00a0", "།", "བླ་མ་"]
    with pytest.raises(KanavaError) as error:
        tokens_from_chunks(text, chunks, character_profile())
    message = str(error.value)
    assert error.value.code == "TOKEN_SNAPSHOT_INVALID"
    assert "Proposed token 6" in message and "scalar 26" in message
    assert r"\u0000a0" in message and r"\u00a0" in message
    assert "omit whitespace-only chunks" in message
    tokens = tokens_from_chunks(text, chunks[:5] + chunks[6:], character_profile())
    assert "".join(token.text for token in tokens).encode() == text.encode()
    assert [token.text for token in tokens if token.kind == "whitespace"] == ["\u00a0", "\r\n"]
    with pytest.raises(KanavaError):
        tokens_from_chunks(text, chunks[:5] + ["བླ་མ་"], character_profile())


def test_occurrence_ownership_cannot_be_satisfied_by_repeated_word():
    source = target_tokens("a a", "bo", character_profile())
    target = target_tokens("the the", "en", character_profile())
    assert validate_alignment(source, target, [group([1, 3], [1, 3])], set()) == []
    with pytest.raises(KanavaError) as e:
        validate_alignment(source, target, [group([1], [1]), group([3], [1])], set())
    assert any(d.code == "ALIGNMENT_OWNERSHIP_INVALID" for d in e.value.diagnostics)


def test_alignment_accepts_surrounding_whitespace_and_punctuation_only_target():
    source = target_tokens("a;b", "bo", character_profile())
    target = target_tokens("; word ", "en", character_profile())
    proposals = [
        ProposedAlignment(
            **group([1, 2], []).model_dump(exclude={"target_token_ids"}), target_spans=[Span(start=0, end=2)]
        ),
        ProposedAlignment(
            **group([3], []).model_dump(exclude={"target_token_ids"}), target_spans=[Span(start=1, end=7)]
        ),
    ]
    groups = canonical_alignment(proposals, target)
    assert [item.target_token_ids for item in groups] == [[1], [3]]
    assert validate_alignment(source, target, groups, set()) == []
    for span in [Span(start=1, end=2), Span(start=1, end=4), Span(start=1, end=8)]:
        proposals[1].target_spans = [span]
        with pytest.raises(KanavaError, match="invalid or partial-token target span"):
            canonical_alignment(proposals, target)


def test_grammar_implicit_and_punctuation_require_explicit_reason():
    source = target_tokens("a;", "bo", character_profile())
    target = target_tokens("the b.", "en", character_profile())
    groups = [
        group([1], [3]),
        group([], [1], "target_grammar", "Definite article supplied for English."),
        group([2], [4], "punctuation"),
    ]
    assert len(validate_alignment(source, target, groups, set())) == 1
    groups[1].reason = None
    with pytest.raises(KanavaError):
        validate_alignment(source, target, groups, set())


@pytest.mark.parametrize("side", ["source", "target"])
@pytest.mark.parametrize("reason", [None, "  "])
def test_one_sided_punctuation_requires_an_actionable_reason(side, reason):
    source = target_tokens("a;" if side == "source" else "a", "bo", character_profile())
    target = target_tokens("b" if side == "source" else "b,", "en", character_profile())
    punctuation = group(
        [2] if side == "source" else [], [2] if side == "target" else [], "punctuation", reason
    )
    groups = [group([1], [1]), punctuation]
    with pytest.raises(KanavaError) as error:
        validate_alignment(source, target, groups, set())
    assert len(error.value.diagnostics) == 1
    diagnostic = error.value.diagnostics[0]
    assert diagnostic.code == "ALIGNMENT_KIND_INVALID" and diagnostic.path == "alignment[1]"
    assert "explicit reason" in diagnostic.message and f"{side}-only" in diagnostic.message
    punctuation.reason = "Punctuation adjusted for English syntax."
    assert validate_alignment(source, target, groups, set()) == []


@pytest.mark.parametrize("kind", ["target_grammar", "source_implicit"])
def test_one_sided_alignment_directions_are_explicit_and_enforced(kind):
    if kind == "target_grammar":
        source, target = "book", "its book"
        groups = [group([1], [3]), group([], [1], kind, "Possessive supplied for English.")]
        reversed_kind, expected_side = "source_implicit", "source-only"
    else:
        source, target = "its book", "book"
        groups = [group([3], [1]), group([1], [], kind, "Possessive left implicit in English.")]
        reversed_kind, expected_side = "target_grammar", "target-only"
    source_tokens = target_tokens(source, "bo", character_profile())
    target_snapshot = target_tokens(target, "en", character_profile())
    assert len(validate_alignment(source_tokens, target_snapshot, groups, set())) == 1
    groups[1].kind = reversed_kind
    with pytest.raises(KanavaError) as error:
        validate_alignment(source_tokens, target_snapshot, groups, set())
    assert len(error.value.diagnostics) == 1
    diagnostic = error.value.diagnostics[0]
    assert diagnostic.code == "ALIGNMENT_KIND_INVALID" and diagnostic.path == "alignment[1]"
    assert reversed_kind in diagnostic.message and expected_side in diagnostic.message
    assert "source_token_ids" in diagnostic.message and "target tokens/spans" in diagnostic.message


def test_transliteration_requires_recoverable_profile():
    source = target_tokens("a", "bo", character_profile())
    target = target_tokens("a", "en", character_profile())
    groups = [group([1], [1], "transliteration", tag="name", profile="3" * 64)]
    with pytest.raises(KanavaError):
        validate_alignment(source, target, groups, set())
    assert validate_alignment(source, target, groups, {"3" * 64}) == []


def test_schema_rejects_unknown_fields_and_coercion():
    with pytest.raises(ValidationError):
        proposal("a").model_validate({**proposal("a").model_dump(), "extra": True})
    with pytest.raises(ValidationError):
        group([1], [1]).model_validate({**group([1], [1]).model_dump(), "source_token_ids": ["1"]})
