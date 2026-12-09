import {el} from './client';
import {changedInstructions, termsChanged} from './labels';
import {
  actorInSentence,
  counted,
  list,
  names,
  personName,
  prose,
  spell,
  wordingChange,
  type Who
} from './thread_view';
import type {CarriedRecord, Proposal, SegmentState} from './types';

/** A passage's story, for the History tab: its review rounds, wording carried from an earlier source, suggestions
 * settled outside a round, and each time it was marked Ready or reopened. Saved versions come from their own list
 * (translation_versions.ts); these events are placed among them by time. The Review tab shows only what is still open
 * (passage_conversation.ts). */

export interface Finding {
  code: string;
  note: string;
  source_token_ids: number[];
  target_spans: {start: number; end: number}[];
  suggestion: string | null;
}
export interface Review {
  review_event_id?: string;
  reviewer_kind: string;
  outcome: string;
  findings: Finding[];
  created_at?: string;
  reused_from_review_id?: string | null /** Another person who made it, in a shared project (#400). */;
  reviewer_username?: string | null;
  superseded?: boolean;
  policy_outdated?: boolean | null;
  policy_collections?: {name: string; revision: number}[];
  /** What changed since, when it was made under earlier instructions: the passage's own glossary terms, and the
   * instructions for every passage (weak spots T6). */ policy_change?: PolicyChange | null;
}
export interface PolicyChange {
  parts: string[];
  terms: string[];
}
/** A Ready decision on a revision: only a person marks it Ready, and a person or an agent may reopen it (#399). */
export interface ReadyChange {
  event_id: string;
  created_at: string;
  ready: boolean;
  by: 'agent' | 'human';
  credential_id?: string | null;
  /** Another person who made it, in a shared project (#400). */ by_username?: string | null;
  /** The label of the agent's hosted grant, where the grant's account can open the project. */ agent_label?: string;
}
export interface Revision {
  pair_revision_id: string;
  revision: number;
  target_text: string;
  origin: string;
  created_at: string;
  reviews: Review[];
  /** Who made it: for a taken suggestion whoever took it, otherwise whoever committed it. */ by?:
    | 'agent'
    | 'human'
    | null;
  imported?: {source_revision: string; source_pair_id: string; alignment_model: string | null};
  ready_events?: ReadyChange[];
}
export interface HistoryEvent {
  key: string;
  time: string;
  who: Who /** Another person's username or Former collaborator, or which agent. */;
  name?: string;
  what: string;
  meta?: string[];
  body: () => Node[];
}

/** Offsets from the server count Unicode scalar values, not UTF-16 units. */
export const scalars = (text: string) => Array.from(text);
export function spanText(text: string, spans: {start: number; end: number}[]) {
  const chars = scalars(text);
  return spans
    .map(span => chars.slice(span.start, span.end).join('').trim())
    .filter(Boolean)
    .join(' … ');
}
export const FINAL_EDIT = 'Final edit · ';
export const finalEdit = (proposal: Proposal) => proposal.reason.startsWith(FINAL_EDIT);
export const reasonOf = (proposal: Proposal) =>
  finalEdit(proposal) ? proposal.reason.slice(FINAL_EDIT.length) : proposal.reason;
/** Who took an accepted suggestion, as a sentence names them; null when no taker was recorded, which is never you (#373). */
export const takerOf = (proposal: Proposal, start = false) =>
  proposal.decided_by === 'agent'
    ? start
      ? 'The agent'
      : 'the agent'
    : proposal.decided_by === 'human'
      ? actorInSentence(proposal.decided_by_username, start)
      : null;
/** Who kept the current wording instead of a suggestion, as a sentence names them. */
export const keeperOf = (proposal: Proposal, start = false) =>
  actorInSentence(proposal.decided_by_username, start);
const outcomeOf = (review: Review) =>
  review.outcome === 'pass'
    ? 'passed it'
    : review.outcome === 'uncertain'
      ? 'was uncertain'
      : 'asked for changes';

/** AI review rounds, oldest first: a review carried to a later revision without change is the same round. */
export function rounds(revisions: Revision[]) {
  const found: {review: Review; revision: Revision}[] = [];
  for (const revision of revisions)
    for (const review of revision.reviews) {
      if (review.reviewer_kind === 'ai' && !review.reused_from_review_id) found.push({review, revision});
    }
  return found;
}

/** The suggestions each earlier round made, which the revision after it answered. They belong to their round, so the
 * Review tab never offers them again as open items. Rounds whose review the current one carried are still current. */
export function roundOffers(revisions: Revision[], state: SegmentState, matched: Set<string>) {
  const head = state.head,
    offers = new Map<string, (Proposal | undefined)[]>();
  const carried = new Set(
    (state.reviews as unknown as Review[]).map(review => review.reused_from_review_id).filter(Boolean)
  );
  for (const {review, revision} of rounds(revisions)) {
    if (
      !head ||
      revision.revision >= head.revision ||
      review.outcome === 'pass' ||
      carried.has(review.review_event_id)
    )
      continue;
    const offered = review.findings.map(finding =>
      finding.suggestion
        ? state.proposals.find(
            p =>
              !matched.has(p.proposal_id) &&
              p.reason === finding.note &&
              p.new_text === finding.suggestion &&
              (p.base_revision ?? revision.revision) <= revision.revision
          )
        : undefined
    );
    offered.forEach(proposal => {
      if (proposal) matched.add(proposal.proposal_id);
    });
    offers.set(review.review_event_id ?? `${revision.revision}`, offered);
  }
  return offers;
}

/** What a carried wording kept, from where, and what Kanava checked before keeping it. */
export function carriedNodes(carried: CarriedRecord) {
  const origin = carried.origin,
    counts = carried.carried;
  const from =
    origin.kind === 'pair_revision'
      ? `${origin.edition_name}, revision ${origin.revision}`
      : `the working draft in ${origin.edition_name}`;
  const nodes: Node[] = [
    prose(
      `From ${from}, passage ${origin.segment_id} of the earlier source. The correction left the Tibetan, its neighbouring passages, the glossary and guidelines, the language and the edition’s purpose unchanged.`
    )
  ];
  if (carried.policy_current === false)
    nodes.push(
      el(
        'p',
        'conv-aside',
        carried.policy_current_when_carried === false
          ? 'It was translated under earlier glossary or guideline instructions, as before the correction. Check it against the current ones.'
          : 'The glossary or guidelines have changed since it was carried. Check it against the current ones.'
      )
    );
  const kept = [
    counts.alignment_groups ? counted(counts.alignment_groups, 'alignment group', 'alignment groups') : '',
    counts.marks ? counted(counts.marks, 'mark', 'marks') : '',
    counts.translation_issues
      ? counted(counts.translation_issues, 'translator’s note', 'translator’s notes')
      : ''
  ].filter(Boolean);
  if (kept.length)
    nodes.push(el('p', 'conv-aside', `Kept ${list(kept)}, checked again against the corrected source.`));
  if (origin.human_ready_revision)
    nodes.push(
      el(
        'p',
        'conv-aside',
        'It was marked Ready in the earlier edition. Ready does not carry over: mark it here once it has been checked.'
      )
    );
  return nodes;
}

/** Every event of the passage's story that is not a saved version, oldest first. */
export function passageEvents(revisions: Revision[], state: SegmentState): HistoryEvent[] {
  const events: HistoryEvent[] = [],
    matched = new Set<string>();
  // The current review's suggestions are its findings' own, in the Review tab: those its points name, as the library
  // matched them to findings, span included (passage_points.py).
  for (const point of state.points ?? [])
    for (const voice of point.voices) if (voice.proposal_id) matched.add(voice.proposal_id);
  const offers = roundOffers(revisions, state, matched);
  rounds(revisions).forEach(({review, revision}, index) => {
    const offered = offers.get(review.review_event_id ?? `${revision.revision}`) ?? [];
    const collections = (review.policy_collections ?? []).map(c => `${c.name} · r${c.revision}`).join(', ');
    events.push({
      key: `review:${review.review_event_id ?? index}`,
      time: review.created_at ?? revision.created_at,
      who: 'reviewer',
      what: outcomeOf(review),
      meta: [`round ${spell(index + 1)}`, `revision ${revision.revision}`],
      body: () => {
        const nodes: Node[] = review.findings.map((finding, f) => {
          const quoted = spanText(revision.target_text, finding.target_spans),
            node = el('div', 'conv-body');
          if (quoted) node.append(el('span', 'conv-quote', `“${quoted}” `));
          node.append(finding.note);
          const proposal = offered[f];
          if (finding.suggestion)
            node.append(
              el(
                'span',
                'conv-quote',
                ` Suggested “${finding.suggestion}”${proposal?.state === 'accepted' ? (takerOf(proposal) ? `, which ${takerOf(proposal)} took` : ', which was taken (who took it was not recorded)') : proposal?.state === 'declined' ? `, which ${keeperOf(proposal)} kept out` : ''}.`
              )
            );
          return node;
        });
        // The record says what changed since: the passage's own terms, or the instructions for every passage.
        const since =
          termsChanged('Reviewed', review.policy_change) ||
          (review.policy_change?.parts.length
            ? `Reviewed before ${changedInstructions(review.policy_change.parts)} changed.`
            : '');
        if (since) nodes.push(el('p', 'conv-aside', since));
        if (collections) nodes.push(el('p', 'conv-aside', `Reviewed with ${collections}.`));
        return nodes;
      }
    });
  });
  // Reviews by a person, which no round counts.
  for (const revision of revisions)
    for (const review of revision.reviews) {
      if (review.reviewer_kind === 'ai' || review.reused_from_review_id) continue;
      const other = review.reviewer_username !== undefined;
      events.push({
        key: `review:${review.review_event_id ?? revision.revision}:you`,
        time: review.created_at ?? revision.created_at,
        who: other ? 'person' : 'you',
        name: other ? personName(review.reviewer_username) : undefined,
        what: outcomeOf(review),
        meta: [`revision ${revision.revision}`],
        body: () => review.findings.map(finding => prose(finding.note))
      });
    }
  // Imported English is accepted exactly as delivered; only its word links are the model's.
  for (const revision of revisions) {
    const imported = revision.imported;
    if (!imported) continue;
    events.push({
      key: `import:${revision.pair_revision_id}`,
      time: revision.created_at,
      who: 'import',
      what: `supplied this English unchanged (${imported.source_pair_id}); ${imported.alignment_model ? `word links by ${imported.alignment_model}` : 'accepted without word links'}`,
      meta: [`revision ${revision.revision}`],
      body: () => []
    });
  }
  // Translation memory: where the wording came from across a source correction.
  for (const kind of ['revision', 'draft'] as const) {
    const carried = state.memory?.carried[kind];
    if (!carried) continue;
    events.push({
      key: `memory:${carried.record_id}`,
      time: carried.created_at,
      who: 'memory',
      what:
        kind === 'revision' ? 'carried the accepted wording forward' : 'carried the working draft forward',
      meta: [carried.current ? 'kept unchanged' : 'revised since'],
      body: () => carriedNodes(carried)
    });
  }
  // Suggestions no finding names that were settled: the editor's final pass, research and external review corrections.
  for (const proposal of state.proposals) {
    if (
      matched.has(proposal.proposal_id) ||
      (proposal.state !== 'accepted' && proposal.state !== 'declined') ||
      !proposal.created_at
    )
      continue;
    const editor = finalEdit(proposal),
      taker = takerOf(proposal, true);
    events.push({
      key: `proposal:${proposal.proposal_id}`,
      time: proposal.created_at,
      who: editor ? 'editor' : 'agent',
      what: editor ? 'suggested a final wording' : 'suggested a wording',
      body: () => {
        const change = el('div', 'conv-body conv-revision');
        change.append(wordingChange(proposal.old_text, proposal.new_text));
        const outcome =
          proposal.state === 'accepted'
            ? taker
              ? `${taker} took it.`
              : 'It was taken; who took it was not recorded.'
            : `${keeperOf(proposal, true)} kept the current wording instead.`;
        return [
          ...(reasonOf(proposal) ? [prose(reasonOf(proposal))] : []),
          change,
          el('p', 'conv-aside', outcome)
        ];
      }
    });
  }
  // Each time it was marked Ready or reopened, on the revision it was decided on. An agent's reopening is the agent's,
  // never You or a person's, named by its grant's label where the library gives one (#399).
  for (const revision of revisions)
    for (const change of revision.ready_events ?? []) {
      const agent = change.by === 'agent',
        other = !agent && change.by_username !== undefined;
      events.push({
        key: `ready:${change.event_id}`,
        time: change.created_at,
        who: agent ? 'agent' : other ? 'person' : 'you',
        name: agent
          ? change.agent_label
            ? `Agent “${change.agent_label}”`
            : undefined
          : other
            ? personName(change.by_username)
            : undefined,
        what: change.ready ? 'marked it Ready' : 'reopened it',
        meta: [`revision ${revision.revision}`],
        body: () => []
      });
    }
  return events.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
}

/** One event as the Review tab draws a message: who, what, when, and what they said. */
export function eventNode(event: HistoryEvent, stamp: (time: string) => HTMLElement) {
  const node = el('article', 'pane-section history-event conv-message'),
    head = el('p', 'conv-message-head');
  node.dataset.event = event.key;
  node.dataset.who = event.who;
  head.append(el('span', 'conv-who', event.name ?? names[event.who]));
  if (['translator', 'reviewer', 'editor', 'agent'].includes(event.who))
    head.append(el('span', 'conv-ai', 'ai'));
  head.append(' ', el('span', 'conv-what', event.what));
  for (const meta of event.meta ?? [])
    head.append(el('span', 'conv-sep', '·'), el('span', 'conv-meta', meta));
  head.append(stamp(event.time));
  node.append(head, ...event.body());
  return node;
}
