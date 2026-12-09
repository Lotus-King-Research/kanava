import {describe, expect, it, vi} from 'vitest';
import type {Alignment, SegmentState, Term, Token} from '../../frontend/src/types';
import {counterpart, excerpt, matchingTerms} from '../../frontend/src/words';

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

// ཆོས་ཀྱི་སྐུ, "the body of dharma": ཆོས་ is dharma and སྐུ is body; ཀྱི་, the, and of are linked to nothing.
const token = (token_id: number, start: number, text: string): Token => ({
  token_id,
  start,
  end: start + Array.from(text).length,
  text,
  kind: text.trim() ? 'lexical' : 'whitespace'
});
const link = (source: number[], target: number[]) =>
  ({source_token_ids: source, target_token_ids: target, kind: 'lexical'}) as Alignment;
const sourceTokens = [token(1, 0, 'ཆོས་'), token(2, 4, 'ཀྱི་'), token(3, 8, 'སྐུ')];
const targetTokens = ['the', ' ', 'body', ' ', 'of', ' ', 'dharma'].map((text, i, all) =>
  token(i + 1, all.slice(0, i).join('').length, text)
);
const state = (draft: Partial<NonNullable<SegmentState['draft']>> | null = null) =>
  ({
    segment: {source_text: 'ཆོས་ཀྱི་སྐུ'},
    head: {target_text: 'the body of dharma', alignment: [link([1], [7]), link([3], [3])]},
    draft,
    source_tokens: {token_snapshot_id: 's1', tokens: sourceTokens},
    target_tokens: targetTokens
  }) as unknown as SegmentState;

describe('counterpart', () => {
  it('gives the words a selection is linked to, in the other text’s order', () => {
    expect(counterpart(state(), 'source', 8, 11)).toBe('body');
    expect(counterpart(state(), 'source', 0, 4)).toBe('dharma');
  });
  it('marks the gap between linked words that are not together', () => {
    expect(counterpart(state(), 'source', 0, 11)).toBe('body … dharma');
    expect(counterpart(state(), 'target', 4, 18)).toBe('ཆོས་ … སྐུ');
  });
  it('gives nothing for a selection of space alone, or of words linked to nothing', () => {
    expect(counterpart(state(), 'target', 3, 4)).toBe('');
    expect(counterpart(state(), 'source', 4, 8)).toBe('');
  });
  it('uses the draft’s own links, and none while they need checking', () => {
    const stale = state({text: 'the body of dharma', alignment_valid: false, alignment: [link([1], [7])]});
    expect(counterpart(stale, 'source', 0, 4)).toBe('');
    const draft = state({text: 'the body of dharma', alignment_valid: true, alignment: [link([2], [5])]});
    expect(counterpart(draft, 'source', 4, 8)).toBe('of');
    expect(counterpart(draft, 'source', 0, 4)).toBe('');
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
