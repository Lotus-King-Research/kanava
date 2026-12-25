import {describe, expect, it} from 'vitest';
import {
  historyOf,
  lastStep,
  moveHistory,
  nextUndo,
  recordChange,
  takeChange,
  type EditState,
  type PassageStep
} from '../../frontend/src/edit_history';

const state = (text: string, source = 'words'): EditState => ({text, marks: [], source, selection: null});
let count = 0;
function edition() {
  const id = `edition-${++count}`;
  return {
    id,
    type(segment: number, before: string, after: string) {
      const key = `${id}:${segment}`;
      recordChange(id, key, segment, historyOf(id, key, state(before)), state(before), state(after), 'paste');
    }
  };
}
const split: PassageStep = {kind: 'split', segment_id: 6, offset: 30};
const done = {before: [6], after: [6, 7]},
  undone = {before: [6, 7], after: [6]};

describe('undo across a split', () => {
  it('takes the split back first, then what was typed before it, each in the passage it was typed in', () => {
    const [one, two, three] = [edition(), edition(), edition()];
    one.type(3, 'three', 'three, better');
    one.type(6, 'six', 'six, better');
    one.type(9, 'nine', 'nine, better');
    moveHistory(one.id, two.id, done, 'do', split);
    expect(nextUndo(one.id)).toBeNull();
    expect(nextUndo(two.id)).toBe(split);
    moveHistory(two.id, three.id, undone, 'undo', split);
    expect(nextUndo(three.id, true)).toBe(split);
    for (const [segment, before, now] of [
      [9, 'nine', 'nine, better'],
      [6, 'six', 'six, better'],
      [3, 'three', 'three, better']
    ] as const) {
      expect(nextUndo(three.id)).toBe(segment);
      // The passage's words have another id in the new edition: what was typed is still undone.
      const history = historyOf(three.id, `${three.id}:${segment}`, state(now, 'other words'));
      expect(takeChange(three.id, history, false)?.before).toEqual(state(before, 'other words'));
    }
    expect(nextUndo(three.id)).toBeNull();
  });
  it('gives the passages after it their new numbers, and undoes what was typed since before the split', () => {
    const [one, two] = [edition(), edition()];
    one.type(9, 'nine', 'nine, better');
    moveHistory(one.id, two.id, done, 'do', split);
    two.type(12, 'twelve', 'twelve, better');
    expect(nextUndo(two.id)).toBe(12);
    takeChange(two.id, historyOf(two.id, `${two.id}:12`, state('twelve, better')), false);
    expect(nextUndo(two.id)).toBe(split);
  });
  it('can take the split back out of order, keeping what was typed since in other passages', () => {
    const [one, two, three] = [edition(), edition(), edition()];
    moveHistory(one.id, two.id, done, 'do', split);
    two.type(7, 'the second part', 'the second part, better');
    two.type(10, 'ten', 'ten, better');
    moveHistory(two.id, three.id, undone, 'undo', split);
    // Passage 10 is 9 again. What was typed in the part is the draft of the whole, and no longer undone here.
    expect(nextUndo(three.id)).toBe(9);
    takeChange(three.id, historyOf(three.id, `${three.id}:9`, state('ten, better')), false);
    expect(nextUndo(three.id)).toBeNull();
  });
  it('does a split again after undoing it, and forgets it once something else is done', () => {
    const [one, two, three, four] = [edition(), edition(), edition(), edition()];
    moveHistory(one.id, two.id, done, 'do', split);
    moveHistory(two.id, three.id, undone, 'undo', split);
    expect(nextUndo(three.id, true)).toBe(split);
    moveHistory(three.id, four.id, done, 'redo', split);
    expect([nextUndo(four.id), nextUndo(four.id, true)]).toEqual([split, null]);
    three.type(1, 'one', 'one, better');
    expect(nextUndo(three.id, true)).toBeNull();
  });
  it('leaves a split made in another window to that window: typing here is undone, in its passage under its new number', () => {
    const [one, two, three] = [edition(), edition(), edition()];
    one.type(9, 'nine', 'nine, better');
    moveHistory(one.id, two.id, done, 'do', split);
    expect(lastStep(two.id)).toBe(split);
    moveHistory(two.id, three.id, {before: [2, 3], after: [2]}, 'do', null);
    expect(lastStep(three.id)).toBeNull();
    expect(nextUndo(three.id)).toBe(9);
  });
});
