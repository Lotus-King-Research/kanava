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
  it('names the English a check found added, and ends its reason as a sentence', () => {
    expect(plainCheck(check('TARGET_GRAMMAR_REVIEW', 'It adds emphasis'), {en: 'indeed'})).toEqual({
      what: 'found added English',
      detail: 'Target grammar review',
      problem: '“indeed” has no counterpart in the Tibetan. It adds emphasis.',
      fix: 'Keep the wording if the English needs it; otherwise take the words out.'
    });
    expect(plainCheck(check('TARGET_GRAMMAR_REVIEW'), {}).problem).toBe(
      'These English words have no counterpart in the Tibetan.'
    );
  });
  it('keeps a reason’s own end', () => {
    expect(plainCheck(check('TARGET_GRAMMAR_REVIEW', ' Is it needed? '), {en: 'so'}).problem).toBe(
      '“so” has no counterpart in the Tibetan. Is it needed?'
    );
  });
  it('names the Tibetan a check found unsaid', () => {
    const found = plainCheck(check('SOURCE_IMPLICIT_REVIEW', 'Implied by context.'), {bo: 'ཀྱང'});
    expect(found.what).toBe('found Tibetan left unsaid');
    expect(found.problem).toBe('“ཀྱང” is not said in the English. Implied by context.');
    expect(plainCheck(check('SOURCE_IMPLICIT_REVIEW'), {}).problem).toBe(
      'These Tibetan words are not said in the English.'
    );
  });
  it('names the glossary’s term and rendering', () => {
    const voice = check('TERMINOLOGY_REVIEW', '', {headword: 'སྟོང་པ་ཉིད', form: 'emptiness'});
    expect(plainCheck(voice, {}).problem).toBe(
      'The glossary renders “སྟོང་པ་ཉིད” as “emptiness”, which is not in the translation.'
    );
    expect(plainCheck(check('TERMINOLOGY_REVIEW'), {}).problem).toBe(
      'The glossary renders its term as its preferred form, which is not in the translation.'
    );
    expect(
      plainCheck(check('DISCOURAGED_RENDERING', '', {headword: 'སྟོང་པ་ཉིད', form: 'voidness'}), {}).problem
    ).toBe('“voidness” is a rendering the glossary discourages for “སྟོང་པ་ཉིད”.');
  });
  it('says a conflict or uncertain boundaries in its own words', () => {
    expect(plainCheck(check('POLICY_CONFLICT', 'Two entries disagree'), {}).problem).toBe(
      'Two entries disagree.'
    );
    expect(plainCheck(check('POLICY_CONFLICT', '', {headword: 'ཆོས'}), {}).problem).toBe(
      'The glossary gives conflicting renderings for “ཆོས”.'
    );
    expect(plainCheck(check('BOUNDARY_UNCERTAIN'), {}).fix).toBe(
      'Check them with Word boundaries, then keep the wording or revise it.'
    );
  });
  it('says something plain for a check it does not know', () => {
    expect(plainCheck(check(null), {})).toEqual({
      what: 'found something to look at',
      detail: 'Check',
      problem: 'A check asks you to look at this wording.',
      fix: ''
    });
    expect(plainCheck(check('NEW_KIND', 'Look again'), {}).detail).toBe('New kind');
  });
});
