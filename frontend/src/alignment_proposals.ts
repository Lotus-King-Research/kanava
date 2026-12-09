import {api, button, el, report} from './client';
import type {Alignment, Token} from './types';

type Proposal = {
  request_id: string;
  job_id: string;
  state: string;
  error: {message: string} | null;
  automatic: boolean;
  source_tokens: Token[];
  target_tokens: Token[];
  previous_alignment: Alignment[] | null;
  result: {
    response: {alignment: Alignment[]; reason: string; uncertainty: string[]};
    diagnostics: {message: string}[];
  } | null;
};

export function alignmentProposals(
  editionId: string,
  segmentId: number,
  actions: {
    prepare: () => Promise<void>;
    decide: (id: string, decision: 'accept' | 'decline') => Promise<void>;
  }
) {
  const root = el('section', 'mapping-proposals'),
    status = el('p', 'muted'),
    list = el('div');
  let signature = '';
  root.append(
    el('h3', '', 'Alignment suggestions'),
    el('p', 'muted', 'Text or word grouping changes queue an alignment suggestion.'),
    button(
      'Propose alignment',
      async () => {
        await actions.prepare();
        await refresh();
      },
      'quiet'
    ),
    status,
    list
  );
  const mapping = (groups: Alignment[] | null, proposal: Proposal) => {
    const block = el('div', 'proposed-mapping');
    if (!groups?.length) {
      block.append(el('p', 'muted', 'No current alignment'));
      return block;
    }
    for (const group of groups) {
      const row = el('div', 'proposed-relationship');
      const words = (tokens: Token[], ids: number[]) => tokens.filter(t => ids.includes(t.token_id));
      const source = words(proposal.source_tokens, group.source_token_ids),
        target = words(proposal.target_tokens, group.target_token_ids);
      const left = el('span', 'tibetan', source.map(t => t.text).join(' ') || '∅'),
        right = el('span', 'translation-preview', target.map(t => t.text).join(' ') || '∅');
      left.title = source.map(t => `Occurrence ${t.token_id} · ${t.start}–${t.end}`).join('\n');
      right.title = target.map(t => `Occurrence ${t.token_id} · ${t.start}–${t.end}`).join('\n');
      row.append(
        left,
        el('span', 'mapping-arrow', '↔'),
        right,
        el('small', 'muted', group.kind.replaceAll('_', ' '))
      );
      if (group.reason) row.append(el('p', 'muted', group.reason));
      block.append(row);
    }
    return block;
  };
  const refresh = async () => {
    const values = await api<Proposal[]>(`/editions/${editionId}/segments/${segmentId}/alignment-proposals`);
    if (!root.isConnected) return;
    const next = JSON.stringify(values);
    if (next === signature) return;
    signature = next;
    list.replaceChildren();
    status.textContent = values.length ? '' : 'No alignment suggestions yet.';
    for (const proposal of values) {
      if (proposal.state === 'superseded') continue;
      const card = el('article', 'mapping-suggestion');
      card.dataset.requestId = proposal.request_id;
      card.append(
        el('p', 'eyebrow', proposal.state),
        el('p', 'muted', proposal.automatic ? 'Queued after an edit' : 'Requested alignment')
      );
      if (proposal.error) card.append(el('p', 'finding', proposal.error.message));
      if (proposal.result) {
        const result = proposal.result;
        const comparison = el('details');
        comparison.open = ['pending', 'conflicted'].includes(proposal.state);
        comparison.append(
          el('summary', '', result.response.reason),
          el('h4', '', 'Current alignment'),
          mapping(proposal.previous_alignment, proposal),
          el('h4', '', 'Suggested alignment'),
          mapping(result.response.alignment, proposal)
        );
        card.append(comparison);
        for (const message of [...result.response.uncertainty, ...result.diagnostics.map(d => d.message)])
          card.append(el('p', 'finding', message));
        if (proposal.state === 'conflicted')
          card.append(
            el('p', 'finding', 'Text, word grouping, or glossary changed. Request a new alignment.')
          );
        if (proposal.state === 'pending')
          card.append(
            button(
              'Accept alignment',
              async () => {
                await actions.decide(proposal.request_id, 'accept');
                await refresh();
              },
              'primary'
            )
          );
        if (['pending', 'conflicted'].includes(proposal.state))
          card.append(
            button(
              'Decline alignment',
              async () => {
                await actions.decide(proposal.request_id, 'decline');
                await refresh();
              },
              'quiet'
            )
          );
      } else if (['queued', 'running', 'paused', 'blocked', 'failed', 'cancelled'].includes(proposal.state)) {
        const control = async (action: string) => {
          await api(`/jobs/${proposal.job_id}/control`, 'POST', {action});
          await refresh();
        };
        if (['queued', 'running'].includes(proposal.state))
          card.append(button('Pause alignment', () => control('pause'), 'quiet'));
        else card.append(button('Retry alignment', () => control('retry'), 'quiet'));
        if (proposal.state !== 'cancelled')
          card.append(button('Cancel alignment', () => control('cancel'), 'quiet'));
      }
      list.append(card);
    }
  };
  const poll = async () => {
    if (!root.isConnected) return;
    try {
      await refresh();
    } catch (error) {
      status.textContent = (error as Error).message;
    }
    if (root.isConnected) setTimeout(() => void poll(), 2000);
  };
  setTimeout(() => void poll().catch(report), 0);
  return root;
}
