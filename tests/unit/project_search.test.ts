import {describe, expect, it, vi} from 'vitest';
import {excerptLine, excerptParts, matchPlace, type ProjectMatch} from '../../frontend/src/project_search';

// Places and excerpts need no elements; client.ts is for the search panel alone.
vi.mock('../../frontend/src/client', () => ({}));

const match = (more: Partial<ProjectMatch>) => ({kind: 'target', segment_id: null, ...more}) as ProjectMatch;
const found = (preview: string, start: number, end: number, preview_start = 0, text_length?: number) =>
  match({preview, start, end, preview_start, text_length});

describe('matchPlace', () => {
  it('names the kind of text, its edition or source, and the passage', () => {
    expect(matchPlace(match({kind: 'source', source_name: 'Lamrim', segment_id: 12}))).toBe(
      'Tibetan · Lamrim · Passage 12'
    );
    expect(matchPlace(match({edition_name: 'Second draft', segment_id: 3}))).toBe(
      'Translation · Second draft · Passage 3'
    );
  });
  it('names a note’s field, other than its body', () => {
    expect(matchPlace(match({kind: 'annotations', field: 'lemma', segment_id: 5}))).toBe(
      'Note · Lemma · Passage 5'
    );
    expect(matchPlace(match({kind: 'annotations', field: 'body', segment_id: 5}))).toBe('Note · Passage 5');
    expect(matchPlace(match({kind: 'annotations', field: 'colophon'}))).toBe('Note · colophon');
  });
  it('calls a note on no passage, edition or field a project note', () => {
    expect(matchPlace(match({kind: 'annotations', field: 'body'}))).toBe('Project note');
  });
});

describe('excerptParts', () => {
  it('splits a whole text around the match', () => {
    expect(excerptParts(found('the body of dharma', 4, 8, 0, 18))).toEqual({
      before: 'the ',
      matched: 'body',
      after: ' of dharma'
    });
  });
  it('starts a cut preview after its first space, so it shows no part word', () => {
    expect(excerptParts(found('dy of dharma and', 12, 18, 6, 16 + 6))).toEqual({
      before: '…of ',
      matched: 'dharma',
      after: ' and'
    });
  });
  it('ends a cut preview at its last space, or after its last tsheg', () => {
    expect(excerptLine(found('the body of dharma and mo', 12, 18, 0, 100))).toBe('the body of dharma and…');
    expect(excerptParts(found('ཆོས་ཀྱི་སྐུ་ལ', 4, 8, 0, 50))).toEqual({
      before: 'ཆོས་',
      matched: 'ཀྱི་',
      after: 'སྐུ་…'
    });
  });
  it('counts by character, not by UTF-16 unit', () => {
    expect(excerptParts(found('a 𝄞 note', 2, 3, 0, 8))).toEqual({before: 'a ', matched: '𝄞', after: ' note'});
  });
});
