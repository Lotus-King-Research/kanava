import {api, button, el} from './client';
import type {SegmentState} from './types';
import {ExternalReviewPane} from './external_reviews';

/** The findings Ready asks you to acknowledge, and the suggestions still waiting for a decision. */
export const reviewFindings = (state: SegmentState) => (state.head?.translation_issues?.length ?? 0) + (state.validation_findings?.length ?? 0) + state.terminology_findings.length + state.reviews.reduce((count, review) => count + review.findings.length, 0);
export const openSuggestions = (state: SegmentState) => state.proposals.filter(proposal => proposal.state === 'pending' || proposal.state === 'conflicted').length;

export function reviewPane(editionId: string, segmentId: number, initial: SegmentState,
  decide: (id: string, decision: 'accept' | 'decline') => Promise<void>, changed?: (state: SegmentState) => void,
  navigate?: () => void | Promise<void>, fix?: (state: SegmentState) => Promise<void>) {
  const root = el('section', 'pane-section review-findings'), status = el('p', 'muted'), content = el('div'), heading = el('div', 'pane-section-header');
  heading.append(el('h3', 'pane-section-label', 'Review & suggestions')); root.append(heading, status, content);
  root.append(new ExternalReviewPane(editionId, segmentId, navigate).root);
  let signature = '', busy = false;
  const render = (state: SegmentState) => {
    const next = JSON.stringify([state.head?.revision, state.draft?.sequence, state.head?.translation_issues, state.validation_findings, state.reviews, state.proposals, state.terminology_findings, state.fix]);
    if (next === signature || busy || content.contains(document.activeElement)) return;
    if (signature) changed?.(state); signature = next; content.replaceChildren();
    if (state.head) content.append(el('p', 'eyebrow', `Accepted revision ${state.head.revision}`));
    if (state.fix) {
      const action = state.fix;
      const active = ['queued', 'running', 'paused', 'blocked', 'failed'].includes(action.state ?? '');
      const stages: Record<string, string> = {fix_passed: 'Correction passed AI review.', fix_uncertain: 'AI review is uncertain. Check the findings.',
        fix_limit: 'Auto-fix reached its round limit. Check the remaining findings.',
        fix_changes_requested: 'AI review still requests changes.',
        fix_unchanged: 'The translation agent did not find a justified correction.'};
      const labels: Record<string, string> = {queued: 'Correction queued', running: action.stage === 'fix_review' ? 'Reviewing the correction' : 'Applying the correction',
        paused: 'Correction paused', blocked: 'Correction blocked', failed: 'Correction failed'};
      const message = action.error || (active ? labels[action.state ?? ''] : stages[action.stage ?? ''] ?? action.unavailable_reason);
      if (message) content.append(el('p', 'muted', message));
      if (action.review_event_id && !active && fix) {
        const control = button('Fix with AI', async () => {
          control.disabled = true;
          try { await fix(state); control.blur(); await refresh(); }
          finally { control.disabled = false; }
        }, 'quiet');
        content.append(control);
      }
    }
    if (!state.reviews.length) content.append(el('p', 'muted', 'No review recorded for this revision yet.'));
    for(const issue of state.head?.translation_issues??[]){
      const item=el('article','translation-uncertainty');item.append(el('h4','','Translation uncertainty'),el('p','finding',issue.note));content.append(item);
    }
    for(const finding of state.validation_findings??[])content.append(el('p','finding',finding.message));
    for (const review of state.reviews) {
      const item = el('article', 'review-result');
      item.append(el('h4', '', `${review.reviewer_kind === 'ai' ? 'AI' : 'Human'} review · ${review.outcome.replaceAll('_', ' ')}`));
      if (review.policy_outdated === true) item.append(el('p', 'finding', 'Reviewed under earlier glossary or guideline instructions.'));
      if (review.policy_collections?.length) item.append(el('p', 'muted', review.policy_collections.map(c => `${c.name} · r${c.revision}`).join(', ')));
      for (const finding of review.findings) item.append(el('p', 'finding', finding.note));
      content.append(item);
    }
    for (const finding of state.terminology_findings) content.append(el('p', 'finding', finding.message));
    for (const proposal of state.proposals) {
      const card = el('article', 'suggestion'); card.tabIndex = 0; card.setAttribute('aria-label', 'Translation suggestion'); card.dataset.proposalId = proposal.proposal_id;
      card.append(el('p', 'eyebrow', proposal.state), el('p', '', proposal.reason), el('small', 'muted', 'BEFORE'),
        el('div', 'before translation-preview', proposal.old_text || 'Insertion'), el('small', 'muted', 'AFTER'),
        el('div', 'after translation-preview', proposal.new_text || 'Deletion'));
      if (proposal.policy_outdated) card.append(el('p', 'finding', 'Suggested under an earlier glossary or guidelines. Check it against the current ones.'));
      const apply = (decision: 'accept' | 'decline') => button(decision === 'accept' ? 'Accept' : 'Decline', async () => {
        if (busy) return; busy = true;
        const buttons = card.querySelectorAll('button'); buttons.forEach(b => b.disabled = true);
        try { await decide(proposal.proposal_id, decision); }
        finally { busy = false; buttons.forEach(b => b.disabled = false); }
        // An explicit decision may replace its own focused controls.
        if (root.isConnected) { if (card.contains(document.activeElement)) (document.activeElement as HTMLElement)?.blur(); await refresh(); }
      }, decision === 'accept' ? 'primary' : 'quiet');
      if (proposal.state === 'pending') card.append(apply('accept'), apply('decline'));
      if (proposal.state === 'conflicted') card.append(el('p', 'finding', 'The target changed. Request a fresh suggestion.'), apply('decline'));
      content.append(card);
    }
  };
  const refresh = async () => {
    const state = await api<SegmentState>(`/editions/${editionId}/segments/${segmentId}`);
    if (!root.isConnected) return;
    status.textContent = ''; render(state);
  };
  const poll = async () => {
    if (!root.isConnected) return;
    if (!root.closest('[hidden], [inert]')) {
      try { await refresh(); } catch (error) { status.textContent = (error as Error).message; }
    }
    if (root.isConnected) setTimeout(() => void poll(), 2000);
  };
  render(initial); setTimeout(() => void poll(), 0); return root;
}
