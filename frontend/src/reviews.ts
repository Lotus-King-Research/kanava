import type {SegmentState} from './types';

/** The findings Ready asks you to acknowledge, and the suggestions still waiting for a decision. */
/** The reviews still owed an answer: a later review of the same kind supersedes an earlier one. */
export const currentReviews = (state: SegmentState) => state.reviews.filter(review => !review.superseded);
export const reviewFindings = (state: SegmentState) => (state.head?.translation_issues?.length ?? 0) + (state.validation_findings?.length ?? 0) + state.terminology_findings.length + currentReviews(state).reduce((count, review) => count + review.findings.length, 0);
export const openSuggestions = (state: SegmentState) => state.proposals.filter(proposal => proposal.state === 'pending' || proposal.state === 'conflicted').length;
