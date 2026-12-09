import type {SegmentState} from './types';

/** The suggestions still waiting for a decision. What else is open on a passage is its points (passage_ready.ts openPoints). */
export const openSuggestions = (state: SegmentState) =>
  state.proposals.filter(proposal => proposal.state === 'pending' || proposal.state === 'conflicted').length;
