import {api, ApiError, button, clientId, el, operation, report} from './client';
import {motion} from './motion';
import {ExternalReviewPane} from './external_reviews';
import {ThreadComposer, type NoteAnchor, type SourceNoteAnchor} from './thread_composer';
import {ACKNOWLEDGED, ThreadView, cap, counted, hash, list, noteThread, noteWho, prose, spell, wordingChange,
  type AnchorSpan, type Thread, type ThreadNote, type ThreadOwner, type Who} from './thread_view';
import {finalEdit, reasonOf, rounds, roundOffers, spanText, takerOf, scalars, type Review, type Revision} from './passage_history';
import type {Note, NoteTools} from './editorial';
import type {MemorySuggestion, PassageMemory, Proposal, SegmentState} from './types';

export {cap, counted, spell} from './thread_view';

/** The passage conversation, the Review tab: what is open about one passage, and your conversations about it. A line
 * says where the passage stands, with chips that count whose turn each open thread is and filter the list. A new note
 * starts at the top. Open threads follow, newest first and never reordered while you read; resolved notes fold to a
 * line. How the passage got here (versions, earlier review rounds, carried wording, settled suggestions) is told once,
 * in History (passage_history.ts). Ready, in the inspector's foot, acknowledges what is still open (main.ts). Nothing
 * here holds a rule: every decision goes through the same operations as the project's Notes. */

interface Comments {thread: ThreadNote; entries: ThreadNote[]; next_after: number | null}
interface Page {entries: ThreadNote[]; total: number; next_before: number | null}
interface WordDraftPreview {edition_name: string; before: string; after: string; preview_ref: string}
type Turn = 'you' | 'translator' | 'open';

/** What the inspector's foot says about the open threads. */
export interface PassageSummary {editionId: string; segmentId: number; yours: number; translator: number; open: number; writing: boolean}
export interface ConversationHost {
  projectId: string; editionId: string; libraryId: string; segmentId: number;
  prepare: () => Promise<void>;
  decide: (proposalId: string, decision: 'accept' | 'decline') => Promise<void>;
  /** Take one offered translation memory wording as a guarded working draft, over exactly the passage state shown. */
  useMemory?: (recordId: string, seen: {sequence: number; revision: number}) => Promise<void>;
  /** A newer state of the passage arrived (counts, the foot, the passage itself). */
  changed: (state: SegmentState) => void;
  summarized: (summary: PassageSummary) => void;
  allNotes: () => Promise<void>;
  /** The project's References: its bibliography and witnesses. */
  references: () => Promise<void>;
  /** What every note can do beyond the conversation: details, history, a new anchor, variant readings. */
  notes: NoteTools;
  currentPassage: () => void | Promise<void>;
  /** Marks the words a thread is about in the passage, or clears the mark. */
  highlight?: (spans: AnchorSpan[] | null) => void;
}
export interface VariantConversationHost extends Pick<ConversationHost, 'projectId' | 'editionId' | 'libraryId' | 'segmentId' | 'prepare'> {
  sourceAnchor: SourceNoteAnchor;
  /** How many threads the anchor has, each time they load (all of them, not only the pages shown). */
  notesChanged?: (total: number) => void;
}

const times = (n: number) => n === 1 ? 'once' : n === 2 ? 'twice' : `${spell(n)} times`;
const humanize = (code: string) => code.replaceAll('_', ' ').toLowerCase();
/** Why the earlier English was not carried across the source correction, as carry_forward.py decided. */
const MEMORY_REASONS: Record<string, string> = {
  source_edited: 'The Tibetan of this passage was corrected, so it is translated again.',
  split: 'This passage was split from a longer one, so it is translated again.',
  merged: 'This passage joins passages that were separate, so it is translated again.',
  split_merged: 'The passage boundaries here were redrawn, so it is translated again.',
  context_changed: 'A neighbouring passage changed, so the sentence around it may read differently; it is translated again.',
  evidence_changed: 'The witness evidence for this passage differs, so it is translated again.',
  policy_changed: 'The glossary or guidelines for this passage changed since it was translated, so it is translated again.',
  language_changed: 'This edition translates into another language.',
  purpose_changed: 'This edition has another name or purpose.',
  mapping_unverified: 'Its alignment could not be checked against the corrected source, so it is translated again.',
  destination_edited: 'This passage already had its own wording here, which was kept.',
  no_translation: 'The earlier edition had no English for this passage.',
  no_lineage: 'Kanava could not match this passage to the earlier source.',
};
/** The chips over the list: whose turn the open threads are. */
const CHIPS: [Turn, string, string][] = [['you', 'for you', 'for you'], ['translator', 'with the translator', 'with the translator'], ['open', 'open note', 'open notes']];

function applied(current: string, proposal: Proposal) {
  const chars = scalars(current);
  return chars.slice(proposal.start, proposal.end).join('') === proposal.old_text
    ? chars.slice(0, proposal.start).join('') + proposal.new_text + chars.slice(proposal.end).join('') : null;
}

export class PassageConversation implements ThreadOwner {
  readonly root = el('section', 'conversation');
  readonly seenAt: string; readonly openedAt = new Date().toISOString();
  private status = el('div', 'conv-status'); private standing = el('p', 'conv-standing'); private chips = el('div', 'conv-chips');
  private composer: ThreadComposer; private filter: Turn | null = null;
  private wordDraftOffer = el('div');
  private openList = el('div', 'conv-threads'); private doneGroup = el('p', 'conv-group', 'Resolved');
  private doneList = el('div', 'conv-threads'); private empty = el('p', 'conv-empty'); private colophon = el('div', 'conv-colophon');
  private problem = el('p', 'conv-error'); private overflow = el('p', 'conv-aside', 'Older notes on this passage are in All project notes.'); private views = new Map<string, ThreadView>();
  private revisions: Revision[] = []; private notes: ThreadNote[] = []; private moreNotes = false;
  private noteLimit = 100;
  private comments = new Map<string, {key: string; entries: ThreadNote[]; nextAfter: number | null}>();
  private alive = true; private timer = 0; private historyKey = ''; private stateKey = ''; private stateTicket = 0; private notesKey = ''; private notesTicket = 0; private reveal = '';
  private external: ExternalReviewPane | null = null;
  private readonly seenKey: string;
  constructor(host: ConversationHost, state: SegmentState);
  constructor(host: VariantConversationHost);
  constructor(readonly host: ConversationHost | VariantConversationHost, private state?: SegmentState) {
    const anchor = this.sourceAnchor;
    this.seenKey = `kanava-seen:${host.libraryId}:${host.editionId}:${host.segmentId}` + (anchor ? `:${anchor.start}:${anchor.end}` : '');
    let seen = ''; try {seen = localStorage.getItem(this.seenKey) ?? '';} catch {/* Without storage nothing is marked new. */}
    this.seenAt = seen;
    this.composer = new ThreadComposer({projectId: host.projectId, editionId: host.editionId, libraryId: host.libraryId, segmentId: host.segmentId,
      sourceAnchor: anchor, prepare: host.prepare, posted: () => this.refreshNotes(),
      details: 'notes' in host && host.notes ? (type, body) => (host as ConversationHost).notes.edit(undefined, undefined, {type, body}) : undefined});
    this.composer.root.classList.add('conv-start');
    this.problem.hidden = true; this.problem.setAttribute('role', 'status'); this.doneGroup.hidden = true;
    this.overflow.hidden = true;
    this.wordDraftOffer.hidden = true;
    this.chips.setAttribute('role', 'group'); this.chips.setAttribute('aria-label', 'Show open threads');
    this.status.append(this.standing, this.chips);
    this.root.append(this.composer.root, this.problem, this.empty, this.openList, this.doneGroup, this.doneList, this.overflow);
    if ('currentPassage' in host) {
      this.external = new ExternalReviewPane(host.editionId, host.segmentId, host.currentPassage);
      const tools = el('div', 'conv-tools'), references = button('References', () => host.references(), 'conv-link');
      tools.append(button('All project notes', () => host.allNotes(), 'conv-link'), references);
      this.root.prepend(this.status, this.wordDraftOffer);
      this.root.append(this.colophon, this.external.root, tools);
    } else this.overflow.replaceChildren(button('Load more notes', async () => {
      this.noteLimit += 100;
      await this.loadNotes();
    }, 'conv-link'));
  }
  get sourceAnchor() {
    return 'sourceAnchor' in this.host ? this.host.sourceAnchor : undefined;
  }
  async mount() {
    this.render();
    const ticket = ++this.stateTicket;
    try {
      const [history] = await Promise.all([this.state ? this.loadHistory(this.state) : null, this.loadNotes()]);
      if (this.alive && ticket === this.stateTicket && history) {this.historyKey = history.key; this.revisions = history.revisions;}
    } catch (error) {this.fail(error);}
    this.render(); this.poll();
  }
  /** Focuses the new-note field; with words selected in the passage, the note is about them. */
  focusComposer(anchor?: NoteAnchor | null) {if (anchor !== undefined) this.composer.setAnchor(anchor); this.composer.focus();}
  /** Shows a note's thread, once it has loaded. */
  show(noteId: string) {this.reveal = noteId; this.revealNow();}
  findNote(rootId: string, id: string) {
    if (rootId === id) return this.notes.find(note => note.annotation_id === id);
    return this.comments.get(rootId)?.entries.find(note => note.annotation_id === id);
  }
  highlight(spans: AnchorSpan[] | null) {if ('highlight' in this.host) this.host.highlight?.(spans);}
  dispose() {
    this.alive = false; clearTimeout(this.timer); this.external?.dispose(); this.highlight(null);
    for (const view of this.views.values()) view.dispose(); this.views.clear();
  }

  /* Loading: the passage (2 s, like the earlier Review tab), its notes and their comments, and its history when a revision or review changes. */
  private poll() {
    clearTimeout(this.timer);
    this.timer = window.setTimeout(async () => {
      if (!this.alive || !this.root.isConnected) return;
      if (!this.root.closest('[hidden], [inert]')) {
        try {await Promise.all([this.refreshState(), this.loadNotes()]); this.problem.hidden = true;}
        catch (error) {this.fail(error);}
      }
      this.poll();
    }, 2000);
  }
  private fail(error: unknown) {this.problem.textContent = error instanceof Error ? error.message : 'The conversation could not refresh.'; this.problem.hidden = false;}
  async refresh() {await Promise.all([this.refreshState(), this.refreshNotes()]);}
  private async refreshState() {
    if (!('changed' in this.host)) return;
    const ticket = ++this.stateTicket;
    const state = await api<SegmentState>(`/editions/${this.host.editionId}/segments/${this.host.segmentId}`);
    if (!this.alive || ticket !== this.stateTicket) return;
    const key = JSON.stringify([state.head?.revision, state.draft?.sequence, state.head?.translation_issues, state.validation_findings, state.reviews,
      state.proposals, state.terminology_findings, state.fix, state.ready, state.needs_policy_review, state.memory,
      state.ready_draft, state.word_draft_available]);
    if (key === this.stateKey) return;
    const history = await this.loadHistory(state);
    if (!this.alive || ticket !== this.stateTicket) return;
    if (history) {this.historyKey = history.key; this.revisions = history.revisions;}
    this.stateKey = key; this.state = state; this.host.changed(state); this.render();
  }
  private async loadHistory(state: SegmentState) {
    const key = JSON.stringify([state.head?.revision ?? 0, state.reviews.length]);
    if (key === this.historyKey) return null;
    const revisions = await api<Revision[]>(`/editions/${this.host.editionId}/segments/${this.host.segmentId}/history`);
    return {key, revisions: [...revisions].sort((a, b) => a.revision - b.revision)};
  }
  async refreshNotes() {this.notesKey = ''; await this.loadNotes(); this.render();}
  private async loadNotes() {
    const params = new URLSearchParams({edition_id: this.host.editionId, scope: 'pair', segment_id: String(this.host.segmentId), state: 'all', query: ''});
    const anchor = this.sourceAnchor;
    if (anchor) {params.set('source_start', String(anchor.start)); params.set('source_end', String(anchor.end));}
    // A slower, older answer never replaces a newer one (an assignment just made, say).
    const ticket = ++this.notesTicket, entries: ThreadNote[] = []; let before = 0, page: Page;
    do {
      params.set('before', String(before));
      page = await api<Page>(`/projects/${this.host.projectId}/threads?${params}`);
      if (!this.alive || ticket !== this.notesTicket) return;
      entries.push(...page.entries); before = page.next_before ?? 0;
    } while (before && entries.length < this.noteLimit);
    const key = JSON.stringify([before, entries.map(note => [note.annotation_id, note.entity_version, note.reply_count, note.activity, note.task?.state, note.task?.updated_at])]);
    if (key === this.notesKey) return;
    const comments = await Promise.all(entries.map(note => this.loadComments(note)));
    if (!this.alive || ticket !== this.notesTicket) return;
    entries.forEach((note, index) => {
      const loaded = comments[index], current = this.comments.get(note.annotation_id);
      // Keep replies paged in while another thread's refresh was in flight.
      if (!current || current.key !== loaded.key || current.entries.length < loaded.entries.length) {
        this.comments.set(note.annotation_id, loaded);
      }
    });
    this.notes = entries; this.moreNotes = page.next_before !== null; this.notesKey = key; this.render();
    if ('notesChanged' in this.host) this.host.notesChanged?.(page.total);
  }
  private async loadComments(note: ThreadNote) {
    const key = JSON.stringify([note.entity_version, note.reply_count, note.activity]);
    const cached = this.comments.get(note.annotation_id);
    if (cached?.key === key) return cached;
    if (!note.reply_count) return {key, entries: [], nextAfter: null};
    const entries: ThreadNote[] = []; let after = 0, next: number | null = null;
    do {
      const page = await api<Comments>(`/projects/${this.host.projectId}/threads/${note.annotation_id}/comments?after=${after}`);
      entries.push(...page.entries); next = page.next_after; after = next ?? 0;
    } while (after && entries.length < 200);
    return {key, entries, nextAfter: next};
  }
  hasMoreComments(id: string) {return this.comments.get(id)?.nextAfter != null;}
  async loadMoreComments(id: string) {
    const current = this.comments.get(id);
    if (!current || current.nextAfter === null) return;
    const page = await api<Comments>(`/projects/${this.host.projectId}/threads/${id}/comments?after=${current.nextAfter}`);
    if (!this.alive || this.comments.get(id) !== current) return;
    this.comments.set(id, {...current, entries: [...current.entries, ...page.entries], nextAfter: page.next_after});
    this.render();
  }

  /* Acting on a note: the same thread operations as the project notes. */
  async changeNote(stale: Note, patch: Record<string, unknown>, expectedRevision?: number) {
    const note = this.notes.find(item => item.annotation_id === stale.annotation_id) ?? stale;
    expectedRevision ??= note.entity_version;
    let changed = false;
    try {
      await this.host.prepare();
      await api(`/projects/${this.host.projectId}/threads/${note.annotation_id}`, 'PATCH', {operation_id: operation(),
        edition_id: note.translation_edition_id ?? this.host.editionId, expected_revision: expectedRevision, ...patch});
      document.dispatchEvent(new Event('kanava:notes-changed'));
      changed = true;
    } catch (error) {report(error);}
    await this.refreshNotes();
    return changed;
  }
  async retryNote(stale: Note) {
    const note = this.notes.find(item => item.annotation_id === stale.annotation_id) ?? stale;
    try {
      await api(`/projects/${this.host.projectId}/threads/${note.annotation_id}/retry`, 'POST', {operation_id: operation(),
        edition_id: note.translation_edition_id ?? this.host.editionId, expected_revision: note.entity_version});
    } catch (error) {report(error);}
    await this.refreshNotes();
  }
  async pauseTask(job: string) {
    try {await api(`/jobs/${job}/control`, 'POST', {action: 'pause'});} catch (error) {report(error);}
    await this.refreshNotes();
  }
  private async decide(proposal: Proposal, decision: 'accept' | 'decline') {
    if (!('decide' in this.host)) return;
    try {await this.host.decide(proposal.proposal_id, decision);} catch (error) {report(error);}
    await this.refreshState().catch(report);
  }

  /* The threads: what is open about the passage, from its state, and its notes. */
  private current() {return this.state?.draft?.text ?? this.state?.head?.target_text ?? '';}
  private tokens(ids: number[]) {
    const wanted = new Set(ids);
    return (this.state?.source_tokens?.tokens ?? []).filter(token => wanted.has(token.token_id)).sort((a, b) => a.start - b.start);
  }
  private tibetan(ids: number[]) {return this.tokens(ids).map(token => token.text).join('').trim();}
  /** The Tibetan words a finding or doubt names, as spans of the source text. */
  private sourceSpans(ids: number[]): AnchorSpan[] {
    const source = scalars(this.state?.segment.source_text ?? '');
    return this.tokens(ids).map(token => ({side: 'source' as const, start: token.start, end: token.end, text: source.slice(token.start, token.end).join('')}));
  }
  private roundOf(review: Review) {
    const found = rounds(this.revisions), index = found.findIndex(round => round.review.review_event_id && round.review.review_event_id === (review.reused_from_review_id ?? review.review_event_id));
    return index < 0 ? found.length || 1 : index + 1;
  }
  private fixActive() {return ['queued', 'running', 'paused', 'blocked', 'failed'].includes(this.state?.fix?.state ?? '');}
  private fixWords() {
    const fix = this.state?.fix; if (!fix || !this.fixActive()) return null;
    if (fix.state === 'paused') return 'Revision paused';
    if (fix.state === 'blocked' || fix.state === 'failed') return 'Revision stopped';
    return fix.stage === 'fix_review' ? 'Reviewer checking…' : 'Translator revising…';
  }
  private threads(): Thread[] {
    const acknowledged = (note: ThreadNote) => !!this.state?.ready && !!this.state.ready_at && (note.created_at ?? note.updated_at) <= this.state.ready_at;
    const notes = this.notes.map(note => noteThread(note, {comments: this.comments.get(note.annotation_id)?.entries ?? [], more: this.hasMoreComments(note.annotation_id),
      acknowledged: acknowledged(note), sourceAnchor: this.sourceAnchor, wordOffer: comment => this.canPreviewNoteInWord(comment) ? () => this.wordDraftControl(comment.annotation_id) : null}));
    if (!this.state) return notes;
    const state = this.state, head = state.head, threads: Thread[] = [], ready = state.ready;
    const fixing = this.fixWords(), current = this.current();
    // Ready acknowledges what was open when it was decided; a note or suggestion that arrives later stays open.
    // Without an argument the item belongs to the approved wording; with one, an arrival that was not recorded is not covered (#373).
    type Arrival = [] | [string | null | undefined];
    const covered = (...arrived: Arrival) => ready && (!arrived.length || !!state.ready_at && !!arrived[0] && arrived[0] <= state.ready_at);
    const settledTurn = (turn: Thread['turn'], ...arrived: Arrival) => covered(...arrived) ? null : turn;
    const openState = (...arrived: Arrival): Thread['state'] => covered(...arrived) ? {text: ACKNOWLEDGED} : fixing ? {text: fixing, tone: fixing.endsWith('…') ? 'working' : undefined} : {text: 'Your turn', tone: 'you'};
    const matched = new Set<string>();
    const proposalNode = (proposal: Proposal, editor: boolean) => this.proposalNode(proposal, current, editor, !!head && (proposal.base_revision ?? head.revision) < head.revision);
    // The current review's findings. A superseded review is History's; a suggestion it made stays decidable on its own.
    const reviews = (state.reviews as unknown as Review[]).filter(review => !review.superseded);
    reviews.forEach((review, r) => {
      const who: Who = review.reviewer_kind === 'ai' ? 'reviewer' : 'you', round = review.reviewer_kind === 'ai' ? this.roundOf(review) : 0;
      const outcome = review.outcome === 'pass' ? 'passed it' : review.outcome === 'uncertain' ? 'is uncertain' : 'asks for a change';
      const meta = round ? [`round ${spell(round)}`] : [];
      // What the review was made under, said once, on its first message.
      const collections = (review.policy_collections ?? []).map(c => `${c.name} · r${c.revision}`).join(', ');
      const under = () => [...review.policy_outdated ? [el('p', 'conv-aside', 'Reviewed under earlier glossary or guideline instructions.')] : [],
        ...collections ? [el('p', 'conv-aside', `Reviewed with ${collections}.`)] : []];
      const findings = review.findings.length ? review.findings : review.outcome === 'pass' ? [] : [null];
      findings.forEach((finding, index) => {
        const proposal = finding?.suggestion ? state.proposals.find(p => !matched.has(p.proposal_id) && p.reason === finding.note && p.new_text === finding.suggestion
          && (finding.target_spans.length !== 1 || p.start === finding.target_spans[0].start && p.end === finding.target_spans[0].end)) : undefined;
        if (proposal) matched.add(proposal.proposal_id);
        const taken = proposal?.state === 'accepted', key = `finding:${review.review_event_id ?? r}:${index}`, version = `${proposal?.state ?? ''}:${hash(current)}:${hash(JSON.stringify([finding, review.outcome, meta, collections, review.policy_outdated]))}:${ready}:${fixing ?? ''}`;
        const spans: AnchorSpan[] = finding ? [...head ? finding.target_spans.map(span => ({side: 'target' as const, start: span.start, end: span.end, text: scalars(head.target_text).slice(span.start, span.end).join('')})) : [],
          ...this.sourceSpans(finding.source_token_ids)] : [];
        threads.push({key, open: true, created: review.created_at ?? head?.created_at ?? '', order: index, spans,
          anchor: finding ? {en: head ? spanText(head.target_text, finding.target_spans) || undefined : undefined, bo: this.tibetan(finding.source_token_ids) || undefined} : {whole: true},
          state: taken && !fixing && !ready ? {text: 'Wording taken'} : openState(), turn: settledTurn(taken ? null : 'you'),
          signature: JSON.stringify([finding, review.outcome, meta, proposal, ready, fixing, current]),
          messages: [{key: `${key}:m:${version}`, who, what: index === 0 || !finding ? outcome : undefined, meta: [...meta, ...finding?.code ? [humanize(finding.code)] : []], time: review.created_at,
            body: () => [prose(finding?.note || (review.outcome === 'uncertain' ? 'The reviewer could not settle this passage.' : 'The reviewer asks for changes.')), ...index === 0 ? under() : [],
              ...proposal ? [proposalNode(proposal, false)] : finding?.suggestion ? [el('p', 'conv-aside', `Suggested: ${finding.suggestion}`)] : []]}]});
      });
    });
    // The translator's own uncertainty, kept with the accepted revision.
    (head?.translation_issues ?? []).forEach((issue, index) => {
      const key = `issue:${head!.revision}:${index}`;
      threads.push({key, open: true, created: head!.created_at, order: 100 + index, anchor: {bo: this.tibetan(issue.source_token_ids) || undefined, whole: !issue.source_token_ids.length},
        spans: this.sourceSpans(issue.source_token_ids), state: openState(), turn: settledTurn('you'), signature: JSON.stringify([issue, ready, fixing]),
        messages: [{key: key + ':m', who: 'translator', what: 'was unsure', meta: [humanize(issue.code)], time: head!.created_at, body: () => [prose(issue.note)]}]});
    });
    // Kanava's own checks: validation and the glossary.
    const checks = [...(state.validation_findings ?? []).map(f => ({what: humanize(f.code), text: f.message})), ...state.terminology_findings.map(f => ({what: 'glossary', text: f.message}))];
    if (checks.length) {
      const key = `checks:${head?.revision ?? 0}`;
      threads.push({key, open: true, created: head?.created_at ?? '', order: 200, anchor: {whole: true}, state: openState(), turn: settledTurn('you'),
        signature: JSON.stringify([checks, ready, fixing]),
        messages: checks.map((check, index) => ({key: `${key}:${index}:${hash(JSON.stringify(check))}`, who: 'checks' as Who, what: check.what, body: () => [prose(check.text)]}))});
    }
    // Suggestions an earlier round made belong to that round, in History.
    roundOffers(this.revisions, state, matched);
    // Suggestions no finding names, still undecided: the editor's final pass, research and external review corrections.
    for (const proposal of state.proposals) {
      if (matched.has(proposal.proposal_id) || proposal.state === 'accepted' || proposal.state === 'declined') continue;
      const editor = finalEdit(proposal), key = `proposal:${proposal.proposal_id}`;
      const whole = proposal.start === 0 && proposal.old_text === (head?.target_text ?? proposal.old_text);
      const spans: AnchorSpan[] = whole ? [] : [{side: 'target', start: proposal.start, end: proposal.end, text: proposal.old_text}];
      threads.push({key, open: true, created: proposal.created_at ?? '', order: 300, signature: JSON.stringify([proposal, ready, fixing, current]), spans,
        anchor: whole ? {whole: true} : {en: proposal.old_text}, state: openState(proposal.created_at), turn: settledTurn('you', proposal.created_at),
        messages: [{key: `${key}:m:${proposal.state}:${hash(current)}`, who: editor ? 'editor' : 'agent', what: editor ? 'suggests a final wording' : 'suggests a wording', time: proposal.created_at,
          body: () => [...reasonOf(proposal) ? [prose(reasonOf(proposal))] : [], proposalNode(proposal, editor)]}]});
    }
    // Earlier English the translation memory offers instead of carrying it, while it differs from the wording.
    const memory = state.memory;
    for (const suggestion of memory?.suggestions ?? []) {
      if (suggestion.current) continue;
      const key = `memory:suggestion:${suggestion.record_id}`;
      threads.push({key, open: true, created: memory!.carried.revision?.created_at ?? '', order: 410,
        anchor: {label: 'Earlier English for this passage'}, turn: null, state: {text: 'Offered'},
        signature: JSON.stringify([suggestion, memory!.reason, current, ready]),
        messages: [{key: `${key}:m:${hash(current)}`, who: 'memory', what: 'offers the earlier wording', meta: [suggestion.edition_name],
          body: () => this.suggestionNodes(memory!, suggestion, current)}]});
    }
    threads.push(...notes);
    return threads;
  }
  private canPreviewNoteInWord(note: ThreadNote): boolean {
    const state = this.state, result = note.translator_result;
    return !!(state?.word_draft_available && result?.applied &&
      result.after === (state.draft?.text ?? state.head?.target_text) &&
      (!note.translation_edition_id || note.translation_edition_id === this.host.editionId));
  }
  private wordDraftControl(noteId?: string) {
    const details = el('details', 'conv-details conv-word-draft');
    const summary = el('summary', '', 'Also apply to Word'), preview = el('div', 'conv-word-preview');
    const status = el('p', 'conv-aside');
    status.setAttribute('role', 'status');
    details.append(summary, status, preview);
    const path = `/editions/${this.host.editionId}/segments/${this.host.segmentId}/word-draft`;
    let active = 0, saved = false;
    details.addEventListener('toggle', async () => {
      const ticket = ++active;
      if (!details.open || saved) return;
      preview.replaceChildren(); status.textContent = 'Preparing Word preview…';
      try {
        await this.host.prepare();
        const proposed = await api<WordDraftPreview>(path + (noteId ? `?note_id=${encodeURIComponent(noteId)}` : ''));
        if (ticket !== active || !details.isConnected || !details.open) return;
        const op = operation(), change = el('div', 'conv-body');
        change.append(wordingChange(proposed.before, proposed.after));
        const save = button('Save Word draft', async () => {
          save.disabled = true;
          try {
            await this.host.prepare();
            if (!details.isConnected || !details.open || ticket !== active) return;
            await api(path, 'POST', {operation_id: op, client_id: clientId, preview_ref: proposed.preview_ref, note_id: noteId ?? null});
            saved = true;
            summary.textContent = 'Word draft saved';
            preview.replaceChildren(); status.textContent = '';
            details.open = false; summary.focus();
          } catch (error) {
            if (error instanceof ApiError && error.status === 409) preview.replaceChildren();
            status.textContent = error instanceof Error ? error.message : 'The Word draft could not be saved.';
          } finally {save.disabled = false;}
        }, 'quiet');
        preview.replaceChildren(el('p', 'conv-aside', `${proposed.edition_name} · draft preview`), change, save);
        status.textContent = '';
      } catch (error) {
        if (ticket === active) status.textContent = error instanceof Error ? error.message : 'The Word preview could not be loaded.';
      }
    });
    return details;
  }
  private renderWordDraftOffer() {
    const state = this.state;
    // A direct text edit has no translator reply to host its Word preview.
    const besideNote = [...this.comments.values()].some(page => page.entries.some(note => this.canPreviewNoteInWord(note)));
    const key = this.notesKey && state?.word_draft_available && state.draft && state.head && !besideNote &&
      state.draft.text !== state.head.target_text ? `${state.head.revision}:${state.draft.sequence}` : '';
    if (this.wordDraftOffer.dataset.draft === key) return;
    this.wordDraftOffer.dataset.draft = key;
    this.wordDraftOffer.hidden = !key;
    this.wordDraftOffer.replaceChildren(...(key ? [this.wordDraftControl()] : []));
  }
  /** Earlier English the memory offers instead of carrying it, and why it was not carried. */
  private suggestionNodes(memory: PassageMemory, suggestion: MemorySuggestion, current: string) {
    const box = el('div', 'conv-proposal'); box.dataset.memory = suggestion.record_id;
    box.append(el('p', 'conv-proposal-label', suggestion.kind === 'draft' ? `Working draft in ${suggestion.edition_name}` : `${suggestion.edition_name}, revision ${suggestion.revision}`));
    const wording = el('p', 'conv-proposal-wording'); wording.append(wordingChange(current, suggestion.target_text)); box.append(wording);
    if (!suggestion.same_source) {
      const bo = el('p', 'conv-aside conv-bo', suggestion.source_text); bo.lang = 'bo';
      box.append(el('p', 'conv-aside', 'It translated this earlier Tibetan:'), bo);
    }
    if (!suggestion.compatible_policy) box.append(el('p', 'conv-aside', 'Made under other glossary or guideline instructions. Check it against the current ones.'));
    const useMemory = (this.host as ConversationHost).useMemory;
    if (!suggestion.current && useMemory) {
      // The guards are the passage as compared here, never a newer draft read after the click.
      const seen = {sequence: this.state?.draft?.sequence ?? 0, revision: this.state?.head?.revision ?? 0};
      const actions = el('div', 'conv-actions');
      actions.append(button('Use this wording', async () => {
        const controls = [...actions.querySelectorAll('button')]; controls.forEach(b => b.disabled = true);
        // A failed use leaves the passage as it was, so the refresh may draw nothing new: the button is offered again.
        try {await useMemory(suggestion.record_id, seen);} catch (error) {report(error); controls.forEach(b => b.disabled = false);}
        await this.refreshState().catch(report);
      }, 'conv-use'));
      box.append(actions);
    }
    return [prose(MEMORY_REASONS[memory.reason] ?? 'The earlier English was not carried forward.'), box];
  }
  private proposalNode(proposal: Proposal, current: string, editor: boolean, earlier = false) {
    const box = el('div', 'conv-proposal'), settled = proposal.state === 'accepted' || proposal.state === 'declined';
    // A suggestion made against an earlier revision cannot apply any more: it can only be dismissed.
    const stale = proposal.state === 'conflicted' || proposal.state === 'pending' && earlier;
    box.dataset.proposal = proposal.proposal_id; box.dataset.state = proposal.state;
    // An undecided suggestion takes focus, so ⌘⌥Y and ⌘⌥N can decide it (main.ts focusedDecision).
    if (!settled) {box.tabIndex = 0; box.setAttribute('aria-label', editor ? 'The editor’s suggested wording' : 'Suggested wording');}
    box.append(el('p', 'conv-proposal-label', settled ? (proposal.state === 'accepted' ? (takerOf(proposal) ? `${cap(takerOf(proposal)!)} took this wording.` : 'This wording was taken; who took it was not recorded.') : 'You kept the current wording instead.') : editor ? 'The editor’s wording' : 'Another wording'));
    const wording = el('p', 'conv-proposal-wording'), after = applied(current, proposal);
    if (settled) wording.textContent = proposal.new_text || 'The words were removed.';
    else wording.append(after !== null ? wordingChange(current, after) : wordingChange(proposal.old_text, proposal.new_text));
    box.append(wording);
    if (!settled && proposal.policy_outdated) box.append(el('p', 'conv-aside', 'Suggested under an earlier glossary or guidelines. Check it against the current ones.'));
    const actions = el('div', 'conv-actions'), decide = (label: string, decision: 'accept' | 'decline', className: string) => button(label, async () => {
      actions.querySelectorAll('button').forEach(b => b.disabled = true);
      await this.decide(proposal, decision);
    }, className);
    if (proposal.state === 'pending' && !stale) actions.append(decide('Use this wording', 'accept', 'conv-use'), decide('Keep the current one', 'decline', 'conv-link'));
    if (stale) {box.append(el('p', 'conv-aside', 'The passage changed since this was suggested.')); actions.append(decide('Dismiss', 'decline', 'conv-link'));}
    if (actions.childElementCount) box.append(actions);
    return box;
  }

  /* Where the passage stands, in one line; the story is History's. */
  private standingText() {
    const state = this.state; if (!state) return '';
    const head = state.head, reviewed = rounds(this.revisions).length, fixing = this.fixWords(), parts: string[] = [];
    if (!head) {
      const carried = state.memory?.carried.draft;
      if (carried?.current) return `Working draft carried from ${carried.origin.edition_name} · ${carried.carried.alignment_groups && state.draft?.alignment_valid ? 'waiting to be accepted' : 'waiting to be aligned and accepted'}`;
      return state.draft?.text ? 'Working draft · not accepted yet' : state.memory?.suggestions.some(s => !s.current) ? 'Not translated yet · earlier English offered below' : 'Not translated yet';
    }
    // Wording carried across a source correction says where it came from until someone changes it.
    const carried = state.memory?.carried.revision;
    parts.push(carried?.current ? `Carried from ${carried.origin.edition_name}` : 'Translated', reviewed ? `reviewed ${times(reviewed)}` : 'not reviewed yet');
    if (state.ready) parts.push('marked Ready');
    else if (fixing) parts.push(fixing[0].toLowerCase() + fixing.slice(1));
    if (state.draft && state.draft.text !== head.target_text) parts.push('working draft not accepted yet');
    if (!state.ready && state.memory?.carried.revision?.current && state.memory.carried.revision.origin.human_ready_revision) parts.push('Ready in the earlier edition does not carry over');
    return parts.join(' · ');
  }
  private colophonNodes() {
    const reviewed = rounds(this.revisions).length, parts = ['translated'];
    if (reviewed) parts.push(reviewed === 1 ? 'reviewed once' : `reviewed in ${spell(reviewed)} rounds`);
    if (this.state?.proposals.some(p => finalEdit(p) && p.state === 'accepted')) parts.push('given a final edit');
    if (this.notes.some(note => noteWho(note) === 'you')) parts.push('settled with you');
    const open = [...this.views.values()].filter(view => view.thread.open && view.thread.state.text === ACKNOWLEDGED).length;
    return [el('span', 'conv-mark'), el('p', 'conv-colophon-head', 'You marked it Ready.'),
      el('p', '', cap(list(parts)) + '.' + (open ? ` ${cap(counted(open, 'open thread', 'open threads'))} acknowledged.` : ''))];
  }
  /** The chips: whose turn the open threads are, each filtering the list to its own. */
  private renderChips(counts: Record<Turn, number>) {
    if (this.filter && !counts[this.filter]) this.filter = null;
    const focused = this.chips.contains(document.activeElement) ? (document.activeElement as HTMLElement).dataset.turn : undefined;
    const chips = CHIPS.filter(([turn]) => counts[turn]).map(([turn, one, many]) => {
      const n = counts[turn], chip = button(turn === 'open' ? `${n} ${n === 1 ? one : many}` : `${n} ${one}`, () => {this.filter = this.filter === turn ? null : turn; this.render();}, 'conv-chip');
      chip.dataset.turn = turn; chip.setAttribute('aria-pressed', String(this.filter === turn)); return chip;
    });
    this.chips.replaceChildren(...chips); this.chips.hidden = !chips.length;
    if (focused) this.chips.querySelector<HTMLElement>(`[data-turn="${focused}"]`)?.focus({preventScroll: true});
  }

  private render() {
    if (!this.alive) return;
    const threads = this.threads(), byOrder = (a: Thread, b: Thread) => a.created < b.created ? 1 : a.created > b.created ? -1 : a.order - b.order;
    const open = threads.filter(thread => thread.open).sort(byOrder), done = threads.filter(thread => !thread.open).sort(byOrder);
    const keys = new Set(threads.map(thread => thread.key));
    for (const [key, view] of this.views) if (!keys.has(key) && !view.root.contains(document.activeElement)) {view.dispose(); this.views.delete(key);}
    const place = (list_: HTMLElement, items: Thread[]) => {
      let previous: HTMLElement | null = null;
      for (const thread of items) {
        let view = this.views.get(thread.key);
        if (!view) {view = new ThreadView(this, thread); this.views.set(thread.key, view);} else view.update(thread);
        const node = view.root;
        if (node.parentElement !== list_ || (previous ? previous.nextElementSibling !== node : list_.firstElementChild !== node)) {
          if (previous) previous.after(node); else list_.prepend(node);
        }
        previous = node;
      }
    };
    place(this.openList, open); place(this.doneList, done);
    const turns = (turn: Thread['turn']) => open.filter(thread => thread.turn === turn).length;
    const counts = {you: turns('you'), translator: turns('translator'), open: turns('open')};
    this.renderChips(counts);
    // A chip shows only its own open threads; the resolved ones wait until it is pressed again.
    for (const thread of open) this.views.get(thread.key)!.root.hidden = !!this.filter && thread.turn !== this.filter;
    this.doneList.hidden = !!this.filter;
    this.doneGroup.hidden = !done.length || !!this.filter; this.overflow.hidden = !this.moreNotes;
    this.empty.hidden = !!threads.length || !!this.sourceAnchor;
    this.empty.textContent = this.state?.head ? 'Nothing is open on this passage.' : 'Nothing has been said about this passage yet.';
    this.standing.textContent = this.standingText(); this.status.hidden = !this.standing.textContent && this.chips.hidden;
    this.renderWordDraftOffer();
    this.colophon.hidden = !this.state?.ready; if (this.state?.ready) this.colophon.replaceChildren(...this.colophonNodes());
    if ('summarized' in this.host) this.host.summarized({editionId: this.host.editionId, segmentId: this.host.segmentId, yours: counts.you, translator: counts.translator, open: counts.open,
      writing: open.some(thread => !!thread.writing)});
    // Only what was on screen counts as seen.
    if (!this.root.closest('[hidden], [inert]')) try {localStorage.setItem(this.seenKey, new Date().toISOString());} catch {/* Seen marks are a convenience. */}
    this.revealNow();
  }
  private revealNow() {
    if (!this.reveal) return;
    const view = this.views.get(`note:${this.reveal}`); if (!view) return;
    if (this.filter) {this.filter = null; this.render(); return;}
    this.reveal = ''; view.root.scrollIntoView({block: 'nearest'});
    view.root.animate({backgroundColor: ['var(--selected)', 'transparent']}, motion('slow'));
  }
}
