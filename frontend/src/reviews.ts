import type {SegmentState} from './types';

/** The findings Ready asks you to acknowledge, and the suggestions still waiting for a decision. */
export const reviewFindings = (state: SegmentState) => (state.head?.translation_issues?.length ?? 0) + (state.validation_findings?.length ?? 0) + state.terminology_findings.length + state.reviews.reduce((count, review) => count + review.findings.length, 0);
export const openSuggestions = (state: SegmentState) => state.proposals.filter(proposal => proposal.state === 'pending' || proposal.state === 'conflicted').length;
