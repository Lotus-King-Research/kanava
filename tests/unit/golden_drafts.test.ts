import {beforeEach, describe, expect, it, vi} from 'vitest';
import {
  clearDraft,
  draftReason,
  keepDraft,
  pendingChange,
  pendingVariants,
  readingDraft
} from '../../frontend/src/golden_drafts';

const memory = new Map<string, string>();
vi.mock('../../frontend/src/account', () => ({
  recoveryStorage: {
    getItem: (key: string) => memory.get(key) ?? null,
    setItem: (key: string, value: string) => void memory.set(key, value),
    removeItem: (key: string) => void memory.delete(key)
  }
}));

const open = {variant_id: 7, reading: 0, decision: null};
const recorded = {variant_id: 8, reading: 1, decision: {reading: 1, reason: 'Two witnesses agree.'}};

describe('unrecorded readings', () => {
  beforeEach(() => memory.clear());

  it('keeps a pick and its reason per variant until it is recorded or discarded', () => {
    keepDraft('prep', open, 2, 'The metre needs it.');
    expect(readingDraft('prep', open)).toEqual({reading: 2, reasons: {'2': 'The metre needs it.'}});
    expect(pendingVariants('prep', [open, recorded])).toEqual(new Set([7]));
    clearDraft('prep', open);
    expect(readingDraft('prep', open)).toBeUndefined();
    expect(memory.size).toBe(0);
  });

  it('drops a draft that holds nothing beyond what is recorded', () => {
    keepDraft('prep', recorded, 1, 'Two witnesses agree.');
    expect(readingDraft('prep', recorded)).toBeUndefined();
    keepDraft('prep', recorded, 1, 'Two witnesses and the commentary agree.');
    expect(pendingChange(recorded, readingDraft('prep', recorded))).toBe(true);
  });

  it('brings back what was written for a reading when the editor returns to it', () => {
    keepDraft('prep', open, 2, 'The metre needs it.');
    keepDraft('prep', open, 3);
    const draft = readingDraft('prep', open);
    expect(draft?.reading).toBe(3);
    expect(draftReason(open, 2, draft)).toBe('The metre needs it.');
    expect(draftReason(recorded, 1)).toBe('Two witnesses agree.');
  });

  it('keeps a draft with its variant when an added variant before it moves it on', () => {
    const site = {variant_id: 7, site: '7', reading: 0, decision: null};
    keepDraft('prep', site, 2, 'The metre needs it.');
    // An editor adds a variant earlier in the text: this one is now the eighth, the draft stays with it.
    const moved = {...site, variant_id: 8};
    expect(readingDraft('prep', moved)).toEqual({reading: 2, reasons: {'2': 'The metre needs it.'}});
    expect(
      pendingVariants('prep', [moved, {variant_id: 7, site: 'site_1', reading: 0, decision: null}])
    ).toEqual(new Set([8]));
    clearDraft('prep', moved);
    expect(memory.size).toBe(0);
  });

  it('treats a damaged or older stored entry as no draft rather than failing the page', () => {
    memory.set('golden-drafts:prep', JSON.stringify({'7': {reading: 2}, '8': null, '9': 'x'}));
    const sites = [open, recorded, {variant_id: 9, reading: 0, decision: null}];
    expect(() => pendingVariants('prep', sites)).not.toThrow();
    expect(pendingVariants('prep', sites).size).toBe(0);
    expect(readingDraft('prep', open)).toBeUndefined();
    keepDraft('prep', open, 2, 'Fresh.');
    expect(readingDraft('prep', open)).toEqual({reading: 2, reasons: {'2': 'Fresh.'}});
    memory.set('golden-drafts:prep', '{not json');
    expect(pendingVariants('prep', sites).size).toBe(0);
  });
});
