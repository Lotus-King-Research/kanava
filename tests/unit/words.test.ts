import {describe, expect, it, vi} from 'vitest';
import type {Term} from '../../frontend/src/types';
import {excerpt, matchingTerms} from '../../frontend/src/words';

// What is tested here builds no elements and reads no dictionary.
vi.mock('../../frontend/src/client', () => ({}));
vi.mock('../../frontend/src/dictionaries', () => ({}));

describe('excerpt', () => {
  it('keeps a text that is short enough, or that lacks the words', () => {
    expect(excerpt('ཆོས་ཀྱི་སྐུ', 'ཀྱི་')).toBe('ཆོས་ཀྱི་སྐུ');
    expect(excerpt('word '.repeat(40), 'needle')).toBe('word '.repeat(40));
  });
  it('cuts a long Tibetan text at syllable boundaries either side of the words', () => {
    const text = 'ཀ་'.repeat(40) + 'བྱང་ཆུབ་' + 'ག་'.repeat(40);
    expect(excerpt(text, 'བྱང་ཆུབ་', 10)).toBe(`…${'ཀ་'.repeat(4)}བྱང་ཆུབ་${'ག་'.repeat(5)}…`);
  });
  it('cuts a long English text at spaces', () => {
    const text = 'word '.repeat(20) + 'needle' + ' word'.repeat(20);
    expect(excerpt(text, 'needle', 12)).toBe('…word word needle word word…');
  });
});

const term = (
  entry_id: string,
  headword: string,
  preferred: string,
  aliases: string[] = [],
  allowed: string[] = []
) => ({entry_id, headword, preferred, aliases, allowed}) as Term;
const terms = [
  term('t1', 'བྱང་ཆུབ་སེམས་དཔའ་', 'bodhisattva', ['བྱང་སེམས་'], ['awakening hero']),
  term('t2', 'ཆོས་', 'Dharma', [], ['teaching', 'phenomenon']),
  term('t3', 'སངས་རྒྱས་', 'buddha')
];
const ids = (found: Term[]) => found.map(t => t.entry_id);

describe('matchingTerms', () => {
  it('finds a term from part of its headword, or a passage that holds it, whatever the final tsheg or shad', () => {
    expect(ids(matchingTerms(terms, 'བྱང་ཆུབ་', ''))).toEqual(['t1']);
    expect(ids(matchingTerms(terms, 'བྱང་ཆུབ་།', ''))).toEqual(['t1']);
    expect(ids(matchingTerms(terms, 'སངས་རྒྱས་ཀྱི་ཆོས་།', ''))).toEqual(['t2', 't3']);
  });
  it('finds a term by an alias', () => {
    expect(ids(matchingTerms(terms, 'བྱང་སེམས', ''))).toEqual(['t1']);
  });
  it('finds a term by its English, in any case', () => {
    expect(ids(matchingTerms(terms, '', 'Teaching'))).toEqual(['t2']);
    expect(ids(matchingTerms(terms, '', 'the Bodhisattva path'))).toEqual(['t1']);
  });
  it('finds nothing for punctuation or an empty selection', () => {
    expect(matchingTerms(terms, '།', '')).toEqual([]);
    expect(matchingTerms(terms, '', '  ')).toEqual([]);
  });
});
