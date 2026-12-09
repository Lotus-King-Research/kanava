"""Compact segmentation must reconstruct source exactly and reject lost atoms."""

import pytest
from pydantic import ValidationError

from kanava.contracts import Manifest, TextVersion
from kanava.errors import KanavaError
from kanava.integrity import digest, materialize_segments, validate_manifest
from kanava.segmentation import IndexedSegmentationResponse, indexed_source, proposals_from_indices


def response(*ranges):
    return IndexedSegmentationResponse(
        segments=[
            dict(
                first_atom=first,
                last_atom=last,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for first, last in ranges
        ]
    )


def test_atoms_are_exact_and_include_mixed_script_punctuation():
    text = '\ufeff༄༅། བོད་ ཡིག།\r\nརྒྱལ༌བ༔ English, 中文 ༢'
    atoms = indexed_source(text)
    assert atoms == [
        [1, '༄'],
        [2, '༅'],
        [3, '།'],
        [4, 'བོད་'],
        [5, 'ཡིག'],
        [6, '།'],
        [7, 'རྒྱལ༌'],
        [8, 'བ'],
        [9, '༔'],
        [10, 'English'],
        [11, ','],
        [12, '中文'],
        [13, '༢'],
    ]
    assert all(value in text for _, value in atoms)


def test_ranges_preserve_bom_crlf_and_every_original_scalar():
    text = '\ufeff  བོད་\tཡིག།\r\n\r\nརྒྱལ་  བ༔\r\n English\u00a0text!  '
    atoms = indexed_source(text)
    choices = response((1, 3), (4, len(atoms)))
    choices.segments[0].formatting = 'h1'
    choices.segments[1].boundary_uncertain = True
    choices.segments[1].boundary_reason = 'Preserve the larger span pending review.'
    proposals = proposals_from_indices(text, choices)
    assert proposals[0].text == 'བོད་\tཡིག།'
    assert proposals[1].text == 'རྒྱལ་  བ༔\r\n English\u00a0text!'
    assert proposals[0].formatting == 'h1'
    assert proposals[1].boundary_reason == choices.segments[1].boundary_reason
    version = TextVersion(
        text_version_id='text',
        parent_text_version_id=None,
        version_reason='Fixture',
        source_artifact_id='source',
        source_text=text,
        source_sha256=digest(text),
        created_at='test',
    )
    segments, parts = materialize_segments(version, proposals)
    manifest = Manifest(
        text_version_id='text',
        source_sha256=digest(text),
        segmentation_profile_ref='a' * 64,
        provenance_ref='b' * 64,
        segments=segments,
        source_parts=parts,
        created_at='test',
    )
    validate_manifest(version, manifest)
    assert ''.join(text[p.source_start : p.source_end] for p in parts) == text
    assert text[parts[0].source_start : parts[0].source_end] == '\ufeff  '
    assert any(text[p.source_start : p.source_end] == '\r\n\r\n' for p in parts)


def test_ai_ranges_determine_boundaries_not_punctuation():
    text = 'བོད་\nཡིག། བོད་ཡིག།'
    assert len(proposals_from_indices(text, response((1, 6)))) == 1
    assert len(proposals_from_indices(text, response((1, 3), (4, 6)))) == 2
    assert proposals_from_indices(text, response((1, 6)))[0].text == text


@pytest.mark.parametrize(
    'ranges', [((2, 3),), ((1, 1), (3, 3)), ((1, 2), (2, 3)), ((1, 4),), ((1, 2),), ((1, 2), (3, 2))]
)
def test_rejects_missing_overlapping_reversed_or_out_of_bounds_atoms(ranges):
    with pytest.raises(KanavaError) as caught:
        proposals_from_indices('བོད་ཡིག།', response(*ranges))
    assert caught.value.code == 'PARTITION_INVALID'


def test_repeated_material_resolves_by_position_and_interior_bom_is_content():
    text = 'བོད་\r\nབོད་\ufeffཡིག།'
    assert indexed_source(text) == [[1, 'བོད་'], [2, 'བོད་'], [3, '\ufeffཡིག'], [4, '།']]
    proposals = proposals_from_indices(text, response((1, 1), (2, 4)))
    assert [p.text for p in proposals] == ['བོད་', 'བོད་\ufeffཡིག།']


def test_strict_schema_and_empty_source():
    value = response((1, 1)).model_dump()
    value['segments'][0]['first_atom'] = '1'
    with pytest.raises(ValidationError):
        IndexedSegmentationResponse.model_validate(value)
    value['segments'][0]['first_atom'] = 1
    value['segments'][0]['text'] = 'Invented source'
    with pytest.raises(ValidationError):
        IndexedSegmentationResponse.model_validate(value)
    assert indexed_source('\ufeff \r\n\t') == []
    with pytest.raises(KanavaError) as caught:
        proposals_from_indices('\ufeff \r\n\t', response((1, 1)))
    assert caught.value.code == 'SOURCE_EMPTY'
