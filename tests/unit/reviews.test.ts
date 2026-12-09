import {describe, expect, it} from 'vitest';
import {openSuggestions} from '../../frontend/src/reviews';
import type {Proposal, SegmentState} from '../../frontend/src/types';

const passage = (...states: string[]) =>
  ({proposals: states.map(state => ({state}) as Proposal)}) as SegmentState;

describe('openSuggestions', () => {
  it('counts the suggestions still waiting for a decision', () => {
    expect(openSuggestions(passage())).toBe(0);
    expect(openSuggestions(passage('pending', 'conflicted', 'accepted', 'declined', 'pending'))).toBe(3);
  });
});
