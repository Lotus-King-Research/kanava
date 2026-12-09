import {describe, expect, it} from 'vitest';
import {
  applyPolicyProseChoice,
  changePolicy,
  changePolicyFields,
  drainPolicyEntries,
  emptyPolicyHistory,
  mergedPolicyPatches,
  movePolicyHistory,
  type PolicyHistory,
  policyAt,
  recordPolicy
} from '../../frontend/src/policy_history';
import type {GlossaryEntry, Policy} from '../../frontend/src/types';

const entry = (entry_id: string, headword: string, preferred: string): GlossaryEntry => ({
  entry_id,
  headword,
  preferred,
  language: 'en',
  aliases: [],
  allowed: [],
  discouraged: [],
  definition: '',
  context: '',
  rationale: '',
  references: [],
  phonetic: '',
  mandatory: false,
  active: true
});
const glossary = (): Policy => ({
  policy_id: 'policy-1',
  name: 'Terms',
  scope: 'project',
  scope_id: 'project-1',
  revision: 3,
  active: true,
  guidelines: {translation: '', terminology: '', style: 'Plain.', context: ''},
  entries: [entry('e1', 'སྟོང་པ་ཉིད', 'emptiness'), entry('e2', 'བྱང་ཆུབ', 'awakening')]
});
const preferred = ['entries', 'e1', 'preferred'];

describe('changing a policy', () => {
  it('records each change for undo and applies it', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    expect(changePolicy(policy, history, ['guidelines', 'style'], 'Plain and warm.', 'Edit style')).toBe(
      true
    );
    expect(policy.guidelines.style).toBe('Plain and warm.');
    expect(history.undo).toHaveLength(1);
    expect(history.undo[0]).toMatchObject({
      label: 'Edit style',
      patches: [{path: ['guidelines', 'style'], before: 'Plain.', after: 'Plain and warm.'}]
    });
  });
  it('records nothing when nothing changes', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    expect(changePolicy(policy, history, ['guidelines', 'style'], 'Plain.', 'Edit style')).toBe(false);
    expect(changePolicyFields(policy, history, [{path: preferred, after: 'emptiness'}], 'Edit')).toBe(false);
    expect(history.undo).toEqual([]);
  });
  it('reads and writes an entry’s fields by its ID, wherever it stands', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    expect(policyAt(policy, ['entries', 'e2', 'preferred'])).toBe('awakening');
    expect(policyAt(policy, ['entries', 'missing', 'preferred'])).toBeNull();
    changePolicy(policy, history, ['entries', 'e2', 'preferred'], 'enlightenment', 'Edit');
    expect(policy.entries[1].preferred).toBe('enlightenment');
    expect(drainPolicyEntries(policy)).toEqual([{id: 'e2', entry: policy.entries[1], index: 1}]);
    expect(drainPolicyEntries(policy)).toEqual([]);
  });
  it('adds a term at the end, and its undo and redo take it out and put it back', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    changePolicy(policy, history, ['entries', 'e3'], entry('e3', 'ཆོས', 'dharma'), 'Add term');
    expect(policy.entries.map(e => e.entry_id)).toEqual(['e1', 'e2', 'e3']);
    movePolicyHistory(policy, history, 'undo');
    expect(policy.entries.map(e => e.entry_id)).toEqual(['e1', 'e2']);
    movePolicyHistory(policy, history, 'redo');
    expect(policy.entries.map(e => e.entry_id)).toEqual(['e1', 'e2', 'e3']);
    expect(policyAt(policy, ['entries', 'e3', 'preferred'])).toBe('dharma');
  });
});

describe('undo and redo', () => {
  it('moves an action between the stacks and returns the focus of each side', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    changePolicy(policy, history, preferred, 'voidness', 'Edit term', {
      beforeFocus: {path: preferred, start: 9},
      afterFocus: {path: preferred, start: 8}
    });
    expect(movePolicyHistory(policy, history, 'undo')).toBe(true);
    expect(policy.entries[0].preferred).toBe('emptiness');
    expect(history.focus).toEqual({path: preferred, start: 9});
    expect([history.undo.length, history.redo.length]).toEqual([0, 1]);
    expect(movePolicyHistory(policy, history, 'redo')).toBe(true);
    expect(policy.entries[0].preferred).toBe('voidness');
    expect(history.focus).toEqual({path: preferred, start: 8});
    expect(movePolicyHistory(policy, history, 'redo')).toBe(false);
  });
  it('a new change clears what could be redone', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    changePolicy(policy, history, preferred, 'voidness', 'Edit');
    movePolicyHistory(policy, history, 'undo');
    changePolicy(policy, history, preferred, 'openness', 'Edit');
    expect(history.redo).toEqual([]);
  });
  it('never overwrites a value saved elsewhere, and changes nothing when one part conflicts', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    changePolicyFields(
      policy,
      history,
      [
        {path: preferred, after: 'voidness'},
        {path: ['guidelines', 'style'], after: 'Warm.'}
      ],
      'Edit both'
    );
    // Another window saved a different style meanwhile.
    policy.guidelines.style = 'Formal.';
    expect(() => movePolicyHistory(policy, history, 'undo')).toThrow(/Undo conflicts with saved changes/);
    expect(policy.entries[0].preferred).toBe('voidness');
    expect(policy.guidelines.style).toBe('Formal.');
    expect(history.undo).toHaveLength(1);
  });
});

describe('typing', () => {
  const type = (policy: Policy, history: PolicyHistory, text: string, at: number) =>
    changePolicy(policy, history, ['guidelines', 'style'], text, 'Edit style', {group: 'style', at});

  it('joins keystrokes less than 800 ms apart into one action', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    type(policy, history, 'Plain. W', 1000);
    type(policy, history, 'Plain. Wa', 1500);
    type(policy, history, 'Plain. War', 2200);
    expect(history.undo).toHaveLength(1);
    expect(history.undo[0].patches[0]).toMatchObject({before: 'Plain.', after: 'Plain. War'});
    type(policy, history, 'Plain. Warm', 3000);
    expect(history.undo).toHaveLength(2);
    movePolicyHistory(policy, history, 'undo');
    movePolicyHistory(policy, history, 'undo');
    expect(policy.guidelines.style).toBe('Plain.');
  });
  it('drops an action whose keystrokes come back to where they began', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    type(policy, history, 'Plain.!', 1000);
    type(policy, history, 'Plain.', 1200);
    expect(history.undo).toEqual([]);
    expect(policy.guidelines.style).toBe('Plain.');
  });
  it('does not join keystrokes while something could be redone', () => {
    const policy = glossary(),
      history = emptyPolicyHistory();
    type(policy, history, 'Plain. W', 1000);
    changePolicy(policy, history, preferred, 'voidness', 'Edit term');
    movePolicyHistory(policy, history, 'undo');
    type(policy, history, 'Plain. Wa', 1100);
    expect(history.undo.map(action => action.patches[0].after)).toEqual(['Plain. W', 'Plain. Wa']);
  });
  it('keeps the actions recorded as they were given', () => {
    const history = emptyPolicyHistory(),
      patch = {path: ['name'], before: 'Terms', after: 'Glossary'};
    expect(recordPolicy(history, {label: 'Rename', patches: [patch], at: 1})).toBe(true);
    patch.after = 'Changed later';
    expect(history.undo[0].patches[0].after).toBe('Glossary');
    expect(
      recordPolicy(history, {label: 'Nothing', patches: [{path: ['name'], before: 'a', after: 'a'}], at: 2})
    ).toBe(false);
  });
});

describe('mergedPolicyPatches', () => {
  it('lists every changed field and term, with the place each term stood', () => {
    const before = glossary(),
      after = glossary();
    after.name = 'Glossary';
    after.guidelines.style = 'Warm.';
    after.guidelines.prose_marks = {style: [{start: 0, end: 4, kind: 'bold', href: null}]};
    after.entries = [entry('e3', 'ཆོས', 'dharma'), {...before.entries[0], preferred: 'voidness'}];
    expect(mergedPolicyPatches(before, after)).toEqual([
      {path: ['name'], before: 'Terms', after: 'Glossary', index: undefined},
      {path: ['guidelines', 'style'], before: 'Plain.', after: 'Warm.', index: undefined},
      {
        path: ['guidelines', 'prose_marks'],
        before: null,
        after: after.guidelines.prose_marks,
        index: undefined
      },
      {path: ['entries', 'e3'], before: null, after: after.entries[0], index: 0},
      {path: ['entries', 'e1'], before: before.entries[0], after: after.entries[1], index: 1},
      {path: ['entries', 'e2'], before: before.entries[1], after: null, index: 1}
    ]);
    expect(mergedPolicyPatches(before, glossary())).toEqual([]);
  });
});

describe('applyPolicyProseChoice', () => {
  const bold = [{start: 0, end: 5, kind: 'bold' as const, href: null}];

  it('takes the chosen text and its marks', () => {
    const policy = glossary();
    applyPolicyProseChoice(policy, ['guidelines', 'style', '__prose__'], {text: 'Plain.', marks: bold});
    expect(policy.guidelines.prose_marks).toEqual({style: bold});
    applyPolicyProseChoice(policy, ['entries', 'e1', 'definition', '__prose__'], {
      text: 'Lack of self.',
      marks: []
    });
    expect(policy.entries[0].definition).toBe('Lack of self.');
    expect(policy.entries[0].prose_marks).toBeUndefined();
  });
  it('removes the marks a choice leaves empty', () => {
    const policy = glossary();
    applyPolicyProseChoice(policy, ['guidelines', 'style', '__prose__'], {text: 'Plain.', marks: bold});
    applyPolicyProseChoice(policy, ['guidelines', 'style', '__prose__'], {text: 'Plain.', marks: []});
    expect(policy.guidelines).not.toHaveProperty('prose_marks');
  });
  it('refuses a term that is no longer there', () => {
    expect(() =>
      applyPolicyProseChoice(glossary(), ['entries', 'gone', 'definition', '__prose__'], {
        text: '',
        marks: []
      })
    ).toThrow('The prose field no longer exists in this comparison.');
  });
});
