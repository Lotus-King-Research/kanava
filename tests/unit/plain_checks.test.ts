import {describe, expect, it} from 'vitest';
import {plainCheck} from '../../frontend/src/plain_checks';
import type {PointVoice} from '../../frontend/src/types';

const check = (code: string | null, note = '', extra: Partial<PointVoice> = {}): PointVoice => ({
  kind: 'check',
  who: 'checks',
  index: 0,
  code,
  note,
  source_token_ids: [],
  target_spans: [],
  ...extra
});

describe('plainCheck', () => {
  it('ends a reason as a sentence and keeps a reason’s own end', () => {
    expect(plainCheck(check('BOUNDARY_UNCERTAIN', 'Two readings fit')).problem).toBe(
      'The Tibetan word boundaries here are uncertain. Two readings fit.'
    );
    expect(plainCheck(check('BOUNDARY_UNCERTAIN', ' Is it one word? ')).problem).toBe(
      'The Tibetan word boundaries here are uncertain. Is it one word?'
    );
  });
  it('names the glossary’s term and rendering', () => {
    const voice = check('TERMINOLOGY_REVIEW', '', {headword: 'སྟོང་པ་ཉིད', form: 'emptiness'});
    expect(plainCheck(voice).problem).toBe(
      'The glossary renders “སྟོང་པ་ཉིད” as “emptiness”, which is not in the translation.'
    );
    expect(plainCheck(check('TERMINOLOGY_REVIEW')).problem).toBe(
      'The glossary renders its term as its preferred form, which is not in the translation.'
    );
    expect(
      plainCheck(check('DISCOURAGED_RENDERING', '', {headword: 'སྟོང་པ་ཉིད', form: 'voidness'})).problem
    ).toBe('“voidness” is a rendering the glossary discourages for “སྟོང་པ་ཉིད”.');
  });
  it('says a conflict or uncertain boundaries in its own words', () => {
    expect(plainCheck(check('POLICY_CONFLICT', 'Two entries disagree')).problem).toBe(
      'Two entries disagree.'
    );
    expect(plainCheck(check('POLICY_CONFLICT', '', {headword: 'ཆོས'})).problem).toBe(
      'The glossary gives conflicting renderings for “ཆོས”.'
    );
    expect(plainCheck(check('BOUNDARY_UNCERTAIN')).fix).toBe(
      'Check them with Word boundaries, then keep the wording or revise it.'
    );
  });
  it('says something plain for a check it does not know', () => {
    expect(plainCheck(check(null))).toEqual({
      what: 'found something to look at',
      detail: 'Check',
      problem: 'A check asks you to look at this wording.',
      fix: ''
    });
    expect(plainCheck(check('NEW_KIND', 'Look again')).detail).toBe('New kind');
  });
});
