"""Preview and apply a confirmed Readable wording change to the matching Word draft."""

from .contracts import DraftSave, Mark, ModelRequest
from .errors import fail
from .integrity import digest, json_bytes, target_tokens


def _replacement(before, after, word, language, profile):
    original, changed, target = (
        [token for token in target_tokens(text, language, profile) if token.kind != 'whitespace']
        for text in (before, after, word)
    )
    left = 0
    while left < min(len(original), len(changed)) and original[left].text == changed[left].text:
        left += 1
    right, changed_end = len(original), len(changed)
    while right > left and changed_end > left and original[right - 1].text == changed[changed_end - 1].text:
        right -= 1
        changed_end -= 1
    if right == left or changed_end == left:
        return None
    old_words = [token.text for token in original[left:right]]
    target_words = [token.text for token in target]
    matches = [
        start
        for start in range(len(target) - len(old_words) + 1)
        if target_words[start : start + len(old_words)] == old_words
    ]
    if len(matches) != 1:
        return None
    start = matches[0]
    return (
        target[start].start,
        target[start + len(old_words) - 1].end,
        after[changed[left].start : changed[changed_end - 1].end],
    )


def _shift_marks(marks, start, end, size):
    delta = size - (end - start)
    adjusted = []
    for mark in marks:
        lo, hi = mark['start'], mark['end']
        if lo >= end:
            lo, hi = lo + delta, hi + delta
        elif lo <= start and hi >= end:
            hi += delta
        elif lo < end and hi > start:
            # Keep the unchanged part of a mark whose boundary falls inside the replacement.
            if lo < start:
                hi = start
            elif hi > end:
                lo, hi = start + size, hi + delta
            else:
                continue
        adjusted.append(Mark.model_validate({**mark, 'start': lo, 'end': hi}))
    return adjusted


class WordDrafts:
    def __init__(self, services):
        self.editor, self.w = services.editor, services.workspace
        self.r = self.w.repo

    def target(self, db, edition):
        if edition.purpose != 'readable' or edition.archived:
            return None
        matches = [
            value['translation_edition_id']
            for value in self.r.entities(db, 'translation_edition', edition.project_id)
            if value['purpose'] == 'close'
            and not value.get('archived')
            and (value['source_edition_id'], value['text_version_id'], value['target_language'])
            == (edition.source_edition_id, edition.text_version_id, edition.target_language)
        ]
        return self.w.edition(db, matches[0]) if len(matches) == 1 else None

    def _plan(self, db, edition_id, segment_id, note_id):
        edition = self.w.edition(db, edition_id)
        word = self.target(db, edition)
        if word is None:
            fail(
                'WORD_DRAFT_UNAVAILABLE',
                'A single active Word edition is needed to preview this change.',
                409,
            )
        project, _ = self.r.entity(db, edition.project_id, kind='project')
        source, _ = self.r.entity(db, edition.source_edition_id, kind='source_edition')
        if project.get('archived') or source['active_text_version_id'] != edition.text_version_id:
            fail('WORD_DRAFT_UNAVAILABLE', 'Open the current source version to preview this change.', 409)
        head, draft = self.w.head(db, edition_id, segment_id), self.w.draft(db, edition_id, segment_id)
        before = head['target_text'] if head else ''
        after = draft['text'] if draft else before
        note_version = None
        if note_id:
            note, note_version = self.r.entity(db, note_id, kind='annotation')
            result = note.get('translator_result') or {}
            if (
                note['project_id'] != edition.project_id
                or note['segment_id'] != segment_id
                or note.get('actor') != 'translator-ai'
                or not result.get('applied')
                or result['after'] != after
            ):
                fail('WORD_DRAFT_UNAVAILABLE', 'The note must describe the current Readable wording.', 409)
            request = self.r.load(db, result['request_id'], ModelRequest, 'model_request')
            context = self.r.document(db, request.context_ref)
            if (
                context.get('translation_edition_id') != edition_id
                or request.text_version_id != edition.text_version_id
            ):
                fail('WORD_DRAFT_UNAVAILABLE', 'The note belongs to another edition or source version.', 409)
            before = result.get('captured_before', result['before'])
        word_id = word.translation_edition_id
        word_head, word_draft = self.w.head(db, word_id, segment_id), self.w.draft(db, word_id, segment_id)
        text = word_draft['text'] if word_draft else word_head['target_text'] if word_head else ''
        change = (
            _replacement(before, after, text, word.target_language, self.w.character(db))
            if before and text
            else None
        )
        if not change:
            fail('WORD_DRAFT_UNAVAILABLE', 'This correction has no single matching replacement in Word.', 409)
        start, end, replacement = change
        word_base = {
            'sequence': word_draft['sequence'] if word_draft else 0,
            'revision': word_head['revision'] if word_head else 0,
        }
        preview = {
            'edition_id': word_id,
            'edition_name': word.name,
            'before': text,
            'after': text[:start] + replacement + text[end:],
        }
        binding = {
            'readable_edition_id': edition_id,
            'segment_id': segment_id,
            'text_version_id': edition.text_version_id,
            'readable_revision': head['revision'] if head else 0,
            'readable_sequence': draft['sequence'] if draft else 0,
            'note_id': note_id,
            'note_version': note_version,
            'word_base': word_base,
            'preview': preview,
        }
        marks = word_draft['marks'] if word_draft else self.editor.retained_marks(db, word_head)
        return (
            {**preview, 'preview_ref': digest(json_bytes(binding))},
            word_base,
            binding,
            _shift_marks(marks, start, end, len(replacement)),
        )

    def preview(self, edition_id, segment_id, note_id):
        with self.r.connection() as db:
            db.execute('BEGIN')
            return self._plan(db, edition_id, segment_id, note_id)[0]

    def save(self, edition_id, segment_id, request):
        payload = {
            'kind': 'apply_word_draft',
            'edition_id': edition_id,
            'segment_id': segment_id,
            'request': request.model_dump(),
        }
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            preview, base, binding, marks = self._plan(db, edition_id, segment_id, request.note_id)
            if preview['preview_ref'] != request.preview_ref:
                fail('REVISION_CONFLICT', 'Readable or Word changed. Open the Word preview again.', 409)
            provenance = self.r.artifact(db, {'schema_version': 1, 'kind': 'word_draft_transfer', **binding})
            saved = self.editor.save_in(
                db,
                preview['edition_id'],
                segment_id,
                DraftSave(
                    client_id=request.client_id,
                    operation_id=request.operation_id,
                    expected_sequence=base['sequence'],
                    expected_parent_revision=base['revision'],
                    text=preview['after'],
                    marks=marks,
                    provenance_ref=provenance,
                ),
            )
            result = {'edition_id': preview['edition_id'], 'draft': saved.model_dump()}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result
