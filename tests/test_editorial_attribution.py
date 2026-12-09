"""Editorial writes keep the request's actor: an agent's work is never retained as a person's (#119, #120)."""

from contextlib import contextmanager

import pytest

from kanava.api import Services
from kanava.completion_contracts import (
    AnnotationReattach,
    BibliographySave,
    GuidelinePresetImport,
    GuidelinePresetSave,
    PhoneticCandidateAccept,
    PhoneticDraftCommit,
    PhoneticDraftSave,
    PhoneticExceptionsSave,
    PresetDraftUse,
    VariantDraft,
    WitnessSave,
)
from kanava.contracts import (
    AnnotationInput,
    AnnotationSave,
    Guidelines,
    PhoneticEdit,
    PhoneticException,
    PolicyDraftContent,
    PolicyDraftSave,
    Reference,
    Variant,
)
from kanava.note_contracts import ThreadPost, ThreadUpdate
from kanava.storage import AUDIT_ACTOR
from scripts.serve_test import seed

# (request actor, retained actor, retained origin)
ACTORS = [('agent', 'agent', 'agent'), ('local-user', 'local-user', 'human')]


@contextmanager
def acting(actor):
    token = AUDIT_ACTOR.set(actor)
    try:
        yield
    finally:
        AUDIT_ACTOR.reset(token)


@pytest.fixture
def library(tmp_path):
    s = Services(tmp_path / 'library')
    return s, seed(s)


def last_event(s, entity_id, kind):
    with s.workspace.repo.connection() as db:
        row = db.execute(
            'SELECT artifact_ref FROM events WHERE entity_id=? AND kind=? ORDER BY sequence DESC LIMIT 1',
            (entity_id, kind),
        ).fetchone()
        return s.workspace.repo.document(db, row[0])


@pytest.mark.parametrize('request_actor,actor,origin', ACTORS)
def test_thread_posts_and_edits_keep_the_request_actor(library, request_actor, actor, origin):
    s, p = library
    pid, eid = p['project']['project_id'], p['editions'][0]['translation_edition_id']
    with acting(request_actor):
        posted = s.note_threads.post(
            pid,
            ThreadPost(
                operation_id='thread-post',
                note_id='note_thread',
                edition_id=eid,
                segment_id=1,
                body='Is this the right term?',
                assigned_to='reviewer',
            ),
        )
        edited = s.note_threads.update(
            pid,
            'note_thread',
            ThreadUpdate(
                operation_id='thread-edit',
                edition_id=eid,
                expected_revision=1,
                body='Is this the right term here?',
            ),
        )
    assert posted['actor'] == posted['last_actor'] == actor
    assert (edited['actor'], edited['last_actor']) == (actor, actor)
    with acting('local-user'):
        settled = s.note_threads.update(
            pid,
            'note_thread',
            ThreadUpdate(
                operation_id='thread-settle', edition_id=eid, expected_revision=2, state='completed'
            ),
        )
    assert (settled['actor'], settled['last_actor']) == (actor, 'local-user')


@pytest.mark.parametrize('request_actor,actor,origin', ACTORS)
def test_phonetic_corrections_keep_the_request_actor_and_stay_protected(
    library, request_actor, actor, origin
):
    s, p = library
    source_id, version_id = (
        p['source_edition']['source_edition_id'],
        p['source_edition']['active_text_version_id'],
    )
    initial = s.phonetics.generate(source_id, 1)
    with acting(request_actor):
        edited = s.phonetics.edit(
            source_id,
            1,
            PhoneticEdit(
                operation_id='direct',
                expected_revision=initial.revision,
                text='Bö yik.',
                reason='Correct the name.',
            ),
            text_version_id=version_id,
        )
        s.phonetic_editing.save(
            source_id,
            1,
            PhoneticDraftSave(
                operation_id='draft',
                client_id='one',
                text_version_id=version_id,
                expected_version=0,
                base_revision=edited['revision'],
                text='Böyik.',
                reason='Join the name.',
            ),
        )
        accepted = s.phonetic_editing.commit(
            source_id,
            1,
            PhoneticDraftCommit(
                operation_id='accept', client_id='one', text_version_id=version_id, expected_version=1
            ),
        )
    for revision in (edited, accepted['revision']):
        assert (revision['origin'], revision['actor']) == (origin, actor)
        assert {unit['origin'] for unit in revision['units']} == {origin}
    assert (
        last_event(s, accepted['revision']['phonetic_revision_id'], 'phonetic.draft_accepted')['actor']
        == actor
    )
    # An explicit correction stays current when new exceptions regenerate the engine reading.
    s.phonetic_editing.exceptions(
        source_id,
        version_id,
        PhoneticExceptionsSave(
            operation_id='exceptions',
            text_version_id=version_id,
            expected_version=0,
            entries=[PhoneticException(entry_id='name', source='བོད་', phonetic='Special')],
        ),
    )
    candidate = s.phonetics.generate(source_id, 1)
    # A fresh engine reading with the new exception, not the cached first generation, waits as a candidate.
    assert candidate.phonetic_revision_id != initial.phonetic_revision_id
    assert candidate.origin == 'engine' and candidate.output_text.startswith('Special')
    assert candidate.exceptions_ref != initial.exceptions_ref
    state = s.phonetic_editing.state(source_id, 1, version_id, 'one')
    assert state['current']['output_text'] == 'Böyik.'
    assert state['current']['phonetic_revision_id'] == accepted['revision']['phonetic_revision_id']
    proposed = next(
        c for c in state['candidates'] if c['phonetic_revision_id'] == candidate.phonetic_revision_id
    )
    with acting(request_actor):
        adopted = s.phonetic_editing.accept_candidate(
            source_id,
            1,
            PhoneticCandidateAccept(
                operation_id='adopt',
                text_version_id=version_id,
                expected_revision=state['current']['revision'],
                candidate_id=proposed['candidate_id'],
                reason='Use the shared exception.',
            ),
        )
    assert (adopted['origin'], adopted['actor']) == (origin, actor)
    assert last_event(s, adopted['phonetic_revision_id'], 'phonetic.candidate_accepted')['actor'] == actor


@pytest.mark.parametrize('request_actor,actor,origin', ACTORS)
def test_witnesses_bibliography_and_guideline_presets_keep_the_request_actor(
    library, request_actor, actor, origin
):
    s, p = library
    pid, eid = p['project']['project_id'], p['editions'][0]['translation_edition_id']
    guidelines = Guidelines(style='Keep honorifics.')
    with acting(request_actor):
        reference = s.editorial.save_reference(
            pid,
            'bibliography_one',
            BibliographySave(
                operation_id='reference', expected_version=0, reference=Reference(title='Derge Kangyur')
            ),
        )
        witness = s.editorial.save_witness(
            pid, 'witness_one', WitnessSave(operation_id='witness', expected_version=0, siglum='D')
        )
        preset = s.policy_extras.save_preset(
            'guideline_preset_one',
            GuidelinePresetSave(operation_id='preset', name='House style', guidelines=guidelines),
        )
        imported = s.policy_extras.import_preset(
            GuidelinePresetImport(
                operation_id='preset-import',
                text='{"name": "Imported style", "guidelines": {"style": "Keep honorifics."}}',
            )
        )
        draft = s.policy_drafts.save(
            'policy_draft_one',
            PolicyDraftSave(
                client_id='one',
                project_id=pid,
                translation_edition_id=eid,
                expected_sequence=0,
                policy=PolicyDraftContent(
                    policy_id='policy_style',
                    name='Style',
                    scope='project',
                    scope_id=pid,
                    guidelines=guidelines,
                ),
            ),
            'policy-draft',
        )
        used = s.policy_extras.preset_use(
            'policy_draft_one',
            PresetDraftUse(
                operation_id='preset-use',
                client_id='one',
                expected_sequence=draft['sequence'],
                preset_id='guideline_preset_one',
                preset_revision=1,
            ),
        )
    assert [item['actor'] for item in (reference, witness, preset, imported)] == [actor] * 4
    assert last_event(s, 'policy_draft_one', 'policy.guideline_preset_used')['actor'] == actor
    assert used['preset_ref']


@pytest.mark.parametrize('request_actor,actor,origin', ACTORS)
def test_annotation_reattachments_and_variant_drafts_keep_the_request_actor(
    library, request_actor, actor, origin, person_actor
):
    s, p = library
    pid = p['project']['project_id']
    source = p['source_edition']
    version_id = source['active_text_version_id']
    with acting('local-user'):
        note = s.annotations.save(
            pid,
            'annotation_variant',
            AnnotationSave(
                operation_id='variant-note',
                expected_revision=0,
                annotation=AnnotationInput(
                    type='pedurma',
                    body='',
                    anchor_side='source',
                    text_version_id=version_id,
                    segment_id=1,
                    start=0,
                    end=3,
                    anchor_text='བོད',
                    variants=[Variant(witness='D', reading='བོང')],
                ),
            ),
        )
    anchor = AnnotationInput.model_validate(
        {**{k: note[k] for k in AnnotationInput.model_fields if k in note}, 'segment_id': 2}
    )
    with acting(request_actor):
        moved = s.editorial.reattach(
            pid,
            'annotation_variant',
            AnnotationReattach(
                operation_id='reattach',
                expected_revision=1,
                anchor=anchor,
                reason='The reading belongs to passage 2.',
            ),
        )
        draft = s.editorial.variant_draft(
            pid,
            'annotation_variant',
            VariantDraft(
                operation_id='variant-draft',
                client_id='one',
                expected_annotation_revision=2,
                source_edition_id=source['source_edition_id'],
                variant_index=0,
            ),
        )
    assert (moved['actor'], moved['last_actor']) == ('local-user', actor)
    assert last_event(s, draft['source_draft_id'], 'source.variant_draft')['actor'] == actor
