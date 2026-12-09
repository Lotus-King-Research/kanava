import {readFileSync} from 'node:fs';
import {describe, expect, it} from 'vitest';
import {
  assignmentLabel,
  changedInstructions,
  count,
  FORMER_COLLABORATOR,
  openItems,
  passageLabel,
  personName,
  quotedList,
  revisionAuthor,
  runState,
  termsChanged
} from '../../frontend/src/labels';

describe('count', () => {
  it('writes the unit singular at one and plural otherwise', () => {
    expect(count(1, 'passage')).toBe('1 passage');
    expect(count(3, 'passage')).toBe('3 passages');
    expect(count(0, 'passage')).toBe('0 passages');
    expect(count(2, 'entry', 'entries')).toBe('2 entries');
  });
  it('groups digits as the reader’s locale does', () => {
    expect(count(12_345, 'passage')).toBe(`${new Intl.NumberFormat().format(12_345)} passages`);
  });
});

describe('openItems', () => {
  it('is empty when nothing is open', () => {
    expect(openItems({points: 0, suggestions: 0, notes: 0})).toBe('');
  });
  it('names each open kind with its unit, in a list', () => {
    expect(openItems({points: 1, suggestions: 0, notes: 0})).toBe('1 point');
    expect(openItems({points: 0, suggestions: 1, notes: 2})).toBe('1 suggestion and 2 notes');
    expect(openItems({points: 2, suggestions: 1, notes: 3})).toBe('2 points, 1 suggestion and 3 notes');
  });
});

describe('names', () => {
  it('names a passage by its number', () => {
    expect(passageLabel(7)).toBe('Passage 7');
    expect(passageLabel('12')).toBe('Passage 12');
  });
  it('says a run’s state as Processing does, never the stored code', () => {
    expect(runState('queued')).toBe('Waiting');
    expect(runState('completed')).toBe('Done');
    expect(runState('waiting_for_model')).toBe('waiting for model');
  });
  it('says whose turn a note is', () => {
    expect(assignmentLabel('translator')).toBe('with the translator');
    expect(assignmentLabel('unassigned')).toBe('unassigned');
    expect(assignmentLabel('reviewer')).toBe('with you');
    expect(assignmentLabel(null)).toBe('with you');
    expect(assignmentLabel(undefined)).toBe('with you');
  });
  it('names another person by username, or as a former collaborator', () => {
    expect(personName('tenzin')).toBe('tenzin');
    expect(personName(null)).toBe(FORMER_COLLABORATOR);
    expect(personName(undefined)).toBe('Former collaborator');
  });
});

describe('lists', () => {
  it('lists what changed in the instructions', () => {
    expect(changedInstructions([])).toBe('the instructions');
    expect(changedInstructions(['glossary'])).toBe('the glossary');
    expect(changedInstructions(['guidelines', 'dictionaries'])).toBe(
      'the guidelines and the reference dictionaries'
    );
    expect(changedInstructions(['glossary', 'baseline', 'language'])).toBe(
      'the glossary, Kanava’s built-in instructions and the target language'
    );
    expect(changedInstructions(['model_version'])).toBe('model version');
  });
  it('quotes words as a list', () => {
    expect(quotedList([])).toBe('');
    expect(quotedList(['a'])).toBe('“a”');
    expect(quotedList(['a', 'b', 'c'])).toBe('“a”, “b” and “c”');
  });
  it('says a review is outdated only when the passage’s own terms changed', () => {
    expect(termsChanged('Reviewed', {terms: ['སྟོང་པ་ཉིད']})).toBe(
      'Reviewed before the glossary changed for “སྟོང་པ་ཉིད”.'
    );
    expect(termsChanged('Suggested', {terms: ['a', 'b']})).toBe(
      'Suggested before the glossary changed for “a” and “b”.'
    );
    expect(termsChanged('Reviewed', {terms: []})).toBe('');
    expect(termsChanged('Reviewed', null)).toBe('');
    expect(termsChanged('Suggested', undefined)).toBe('');
  });
});

describe('revisionAuthor', () => {
  it('names the person using Kanava, or another person of a shared project', () => {
    expect(revisionAuthor('reviewer')).toBe('You');
    expect(revisionAuthor('human')).toBe('You');
    expect(revisionAuthor('reviewer', 'tenzin')).toBe('tenzin');
    expect(revisionAuthor('reviewer', null)).toBe('Former collaborator');
  });
  it('names the AI, agents, Kanava’s own automation and imports', () => {
    expect(revisionAuthor('translator')).toBe('Translator · AI');
    expect(revisionAuthor('ai')).toBe('Translator · AI');
    expect(revisionAuthor('agent')).toBe('Agent');
    expect(revisionAuthor('kanava-automation')).toBe('Kanava');
    expect(revisionAuthor('imported')).toBe('Imported English');
    expect(revisionAuthor('accepted_suggestion')).toBe('Accepted suggestion');
  });
  it('never shows a code: an unknown author is Not recorded', () => {
    expect(revisionAuthor('unknown')).toBe('Not recorded');
    expect(revisionAuthor('agent_run')).toBe('Not recorded');
  });
  it('writes only the names PRODUCT.md’s naming table lists', () => {
    const product = readFileSync(new URL('../../docs/PRODUCT.md', import.meta.url), 'utf8');
    const row = product.split('\n').find(line => line.startsWith('| Who made a revision |'));
    expect(row).toBeDefined();
    const codes = [
      'reviewer',
      'translator',
      'agent',
      'kanava-automation',
      'imported',
      'accepted_suggestion',
      'x'
    ];
    for (const name of codes.map(code => revisionAuthor(code))) expect(row).toContain(name);
  });
});
