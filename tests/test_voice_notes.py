"""Voice notes: a person records, others listen; no model reads a recording."""

import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import PairRevision, PublicationRequest
from kanava.file_backups import export_library, restore_library
from kanava.storage import identity
from kanava.voice_notes import MAX_VOICE_BYTES
from scripts.serve_test import seed

# The first bytes of each container a browser records, then some audio-like filler.
MP4 = b'\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A isom' + bytes(range(256)) * 8
WEBM = b'\x1a\x45\xdf\xa3' + b'\x9f' * 600
OGG = b'OggS' + b'\x00' * 600


@pytest.fixture
def voice(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        s = app.state.services
        p = seed(s)
        with s.workspace.repo.transaction() as db:
            db.execute("UPDATE jobs SET state='cancelled'")
        yield client, s, p['project']['project_id'], p['editions'][0]['translation_edition_id']


def upload(client, pid, data=MP4):
    return client.post(
        f'/api/projects/{pid}/voice', content=data, headers={'Content-Type': 'application/octet-stream'}
    )


def post(client, pid, eid, *, voice=None, body='', **kw):
    kw.setdefault('assigned_to', 'reviewer')
    value = {
        'operation_id': identity(),
        'note_id': identity('note_'),
        'edition_id': eid,
        'segment_id': 1,
        'body': body,
        **kw,
    }
    if voice is not None:
        value['voice'] = voice
    return client.post(f'/api/projects/{pid}/threads', json=value)


def clip(ref, duration_ms=4200):
    return {'ref': ref, 'duration_ms': duration_ms, 'peaks': [10, 60, 100, 40]}


def test_a_recording_is_posted_listened_to_and_kept_through_edits(voice):
    client, s, pid, eid = voice
    stored = upload(client, pid).raise_for_status().json()
    assert stored['media_type'] == 'audio/mp4' and stored['bytes'] == len(MP4)
    # The same bytes are kept once.
    assert upload(client, pid).json()['voice_ref'] == stored['voice_ref']
    note = post(client, pid, eid, voice=clip(stored['voice_ref'])).raise_for_status().json()
    assert note['body'] == '' and note['voice'] == {**clip(stored['voice_ref']), 'media_type': 'audio/mp4'}
    path = f"/api/projects/{pid}/threads/{note['annotation_id']}/voice"
    whole = client.get(path)
    assert whole.status_code == 200 and whole.content == MP4
    assert whole.headers['content-type'] == 'audio/mp4'
    assert whole.headers['accept-ranges'] == 'bytes'
    assert whole.headers['content-security-policy'] == "default-src 'none'; sandbox"
    part = client.get(path, headers={'Range': 'bytes=0-1'})
    assert part.status_code == 206 and part.content == MP4[:2]
    assert part.headers['content-range'] == f'bytes 0-1/{len(MP4)}'
    tail = client.get(path, headers={'Range': 'bytes=-4'})
    assert tail.status_code == 206 and tail.content == MP4[-4:]
    rest = client.get(path, headers={'Range': 'bytes=100-'})
    assert rest.content == MP4[100:]
    assert client.get(path, headers={'Range': f'bytes={len(MP4)}-'}).status_code == 416
    # The words beside it can be added and cleared again; the recording stays.
    patch = f"/api/projects/{pid}/threads/{note['annotation_id']}"
    edit = {'edition_id': eid, 'operation_id': identity()}
    captioned = client.patch(
        patch, json={**edit, 'expected_revision': 1, 'body': 'Listen to the second line.'}
    )
    captioned = captioned.raise_for_status().json()
    cleared = (
        client.patch(patch, json={**edit, 'operation_id': identity(), 'expected_revision': 2, 'body': ''})
        .raise_for_status()
        .json()
    )
    assert captioned['voice'] == cleared['voice'] == note['voice'] and cleared['body'] == ''
    # A reply in voice, listed with the thread.
    reply_ref = upload(client, pid, WEBM).json()['voice_ref']
    reply = post(client, pid, eid, voice=clip(reply_ref, 900), parent_id=note['annotation_id'])
    reply = reply.raise_for_status().json()
    assert reply['voice']['media_type'] == 'audio/webm'
    thread = client.get(f"/api/projects/{pid}/threads/{note['annotation_id']}/comments").json()
    assert [entry.get('voice', {}).get('ref') for entry in thread['entries']] == [reply_ref]
    assert client.get(f"/api/projects/{pid}/threads/{reply['annotation_id']}/voice").content == WEBM


def test_only_recordings_are_kept_and_a_text_note_still_needs_words(voice):
    client, s, pid, eid = voice
    refused = upload(client, pid, b'<html>not audio</html>')
    assert (refused.status_code, refused.json()['code']) == (415, 'VOICE_FORMAT')
    assert upload(client, pid, b'').json()['code'] == 'SCHEMA_INVALID'
    large = upload(client, pid, b'OggS' + bytes(MAX_VOICE_BYTES))
    assert (large.status_code, large.json()['code']) == (413, 'VOICE_TOO_LARGE')
    assert upload(client, pid, OGG).json()['media_type'] == 'audio/ogg'
    assert upload(client, 'project_missing').status_code == 404
    empty = post(client, pid, eid)
    assert (empty.status_code, empty.json()['code']) == (422, 'SCHEMA_INVALID')
    missing = post(client, pid, eid, voice=clip('0' * 64))
    assert (missing.status_code, missing.json()['code']) == (404, 'VOICE_MISSING')
    # Only an uploaded recording, not any stored artifact, can be a voice note's.
    with s.workspace.repo.transaction() as db:
        document = s.workspace.repo.artifact(db, {'not': 'audio'})
    assert post(client, pid, eid, voice=clip(document)).json()['code'] == 'VOICE_MISSING'
    ref = upload(client, pid).json()['voice_ref']
    assert post(client, pid, eid, voice=clip(ref, 300001)).status_code == 422
    text = post(client, pid, eid, body='Words only.').raise_for_status().json()
    absent = client.get(f"/api/projects/{pid}/threads/{text['annotation_id']}/voice")
    assert (absent.status_code, absent.json()['code']) == (404, 'VOICE_MISSING')


def test_the_translator_and_source_commentary_never_get_a_recording(voice):
    client, s, pid, eid = voice
    ref = upload(client, pid).json()['voice_ref']
    asked = post(client, pid, eid, voice=clip(ref), assigned_to='translator')
    assert (asked.status_code, asked.json()['code']) == (409, 'VOICE_UNAVAILABLE')
    translator = (
        post(client, pid, eid, body='Please revise.', assigned_to='translator').raise_for_status().json()
    )
    reply = post(client, pid, eid, voice=clip(ref), parent_id=translator['annotation_id'])
    assert reply.json()['code'] == 'VOICE_UNAVAILABLE'
    spoken = post(client, pid, eid, voice=clip(ref)).raise_for_status().json()
    patch = f"/api/projects/{pid}/threads/{spoken['annotation_id']}"
    handed = client.patch(
        patch,
        json={
            'operation_id': identity(),
            'edition_id': eid,
            'expected_revision': 1,
            'assigned_to': 'translator',
        },
    )
    assert handed.json()['code'] == 'VOICE_UNAVAILABLE'
    # A written thread with a voice reply stays with people too.
    written = post(client, pid, eid, body='What do you hear here?').raise_for_status().json()
    post(client, pid, eid, voice=clip(ref), parent_id=written['annotation_id']).raise_for_status()
    handed = client.patch(
        f"/api/projects/{pid}/threads/{written['annotation_id']}",
        json={
            'operation_id': identity(),
            'edition_id': eid,
            'expected_revision': 1,
            'assigned_to': 'translator',
        },
    )
    assert handed.json()['code'] == 'VOICE_UNAVAILABLE'
    source = post(client, pid, eid, voice=clip(ref), source_anchor={'start': 0, 'end': 2, 'text': 'བོ'})
    assert source.json()['code'] == 'VOICE_UNAVAILABLE'


def test_models_and_pages_see_only_the_words_beside_a_recording(voice):
    client, s, pid, eid = voice
    ref = upload(client, pid).json()['voice_ref']
    spoken = post(client, pid, eid, voice=clip(ref)).raise_for_status().json()
    captioned = post(client, pid, eid, voice=clip(ref), body='The second line, as I read it.').json()
    written = post(client, pid, eid, body='Written only.').raise_for_status().json()
    head = s.editor.state(eid, 1)['head']
    with s.workspace.repo.connection() as db:
        notes = s.annotations.review_notes(db, PairRevision.model_validate(head))
        ids = {note['annotation_id'] for note in notes}
        assert spoken['annotation_id'] not in ids
        assert {captioned['annotation_id'], written['annotation_id']} <= ids
        source_id = s.workspace.edition(db, eid).source_edition_id
    request = PublicationRequest(
        source_edition_id=source_id, translation_edition_id=eid, annotation_types=['editorial']
    )
    document = s.publications.capture(pid, request, 'capture-voice')
    published = {note.annotation_id for note in document.annotations}
    assert spoken['annotation_id'] not in published
    assert {captioned['annotation_id'], written['annotation_id']} <= published


def test_a_backup_keeps_recordings_as_audio_files(voice, tmp_path):
    client, s, pid, eid = voice
    ref = upload(client, pid).json()['voice_ref']
    note = post(client, pid, eid, voice=clip(ref)).raise_for_status().json()
    files = tmp_path / 'files'
    export_library(s.workspace.repo.directory, files)
    kept = files / 'artifacts' / ref[:2] / f'{ref}.m4a'
    assert kept.read_bytes() == MP4
    target = tmp_path / 'restored'
    restore_library(files, target)
    with TestClient(create_app(target, enable_workers=False), base_url='http://localhost') as restored:
        heard = restored.get(f"/api/projects/{pid}/threads/{note['annotation_id']}/voice")
        assert heard.content == MP4
