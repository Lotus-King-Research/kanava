import {api, ApiError, button, clientId, el, operation, report} from './client';
import {motion} from './motion';
import {timestamp} from './dates';
import {renderNoteBody} from './note_body';
import {ExternalReviewPane} from './external_reviews';
import {ThreadComposer, type SourceNoteAnchor} from './thread_composer';
import {closeReasonDialog, postHistory, type ThreadNote} from './note_threads';
import type {Note, NoteTools} from './editorial';
import type {CarriedRecord, MemorySuggestion, PassageMemory, Proposal, SegmentState} from './types';

/** The passage conversation, the Review tab: everything raised, answered, changed and checked about one passage,
 * told as threads. A sentence says where the passage stands. A new thread starts at the top. Open threads follow,
 * newest first and never reordered while you read, and each says whose turn it is; resolved ones fold to a line.
 * A review finding is a thread, and the round that answered it (the revision and the next review) is told in it.
 * Ready, in the inspector's foot, acknowledges what is still open (main.ts). Nothing here holds a rule: every
 * decision goes through the operations the earlier Review and Notes tabs used. */

export type Who = 'you' | 'translator' | 'reviewer' | 'editor' | 'agent' | 'checks' | 'memory' | 'imported' | 'import' | 'unattributed';
const names: Record<Who, string> = {you: 'You', translator: 'Translator', reviewer: 'Reviewer', editor: 'Editor', agent: 'Agent',
  checks: 'Checks', memory: 'Translation memory', imported: 'Imported evidence', import: 'Import', unattributed: 'Unattributed'};
const agents = new Set<Who>(['translator', 'reviewer', 'editor', 'agent']);

export interface Finding {code: string; note: string; source_token_ids: number[]; target_spans: {start: number; end: number}[]; suggestion: string | null}
export interface Review {review_event_id?: string; reviewer_kind: string; outcome: string; findings: Finding[]; created_at?: string;
  reused_from_review_id?: string | null; superseded?: boolean; policy_outdated?: boolean | null; policy_collections?: {name: string; revision: number}[]}
interface Revision {pair_revision_id: string; revision: number; target_text: string; origin: string; created_at: string; reviews: Review[];
  /** Who made it: for a taken suggestion whoever took it, otherwise whoever committed it. */ by?: 'agent' | 'human' | null;
  imported?: {source_revision: string; source_pair_id: string; alignment_model: string | null}}
interface Comments {thread: ThreadNote; entries: ThreadNote[]; next_after: number | null}
interface Page {entries: ThreadNote[]; total: number; next_before: number | null}
interface WordDraftPreview {edition_name: string; before: string; after: string; preview_ref: string}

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
}
export interface VariantConversationHost extends Pick<ConversationHost, 'projectId' | 'editionId' | 'libraryId' | 'segmentId' | 'prepare'> {
  sourceAnchor: SourceNoteAnchor;
  /** How many threads the anchor has, each time they load (all of them, not only the pages shown). */
  notesChanged?: (total: number) => void;
}

const NUMBERS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve'];
export const spell = (n: number) => NUMBERS[n] ?? String(n);
export const counted = (n: number, one: string, many: string) => `${spell(n)} ${n === 1 ? one : many}`;
export const cap = (text: string) => text ? text[0].toUpperCase() + text.slice(1) : text;
const ACKNOWLEDGED = 'Acknowledged at Ready';
/** Who took an accepted suggestion, as a sentence names them; null when no taker was recorded, which is never you (#373). */
const takerOf = (proposal: Proposal) => proposal.decided_by === 'agent' ? 'the agent' : proposal.decided_by === 'human' ? 'you' : null;
/** Who made a revision that took a suggestion: only a recorded human is you. */
const byWho = (by: Revision['by']): Who => by === 'agent' ? 'agent' : by === 'human' ? 'you' : 'unattributed';
const times = (n: number) => n === 1 ? 'once' : n === 2 ? 'twice' : `${spell(n)} times`;
const list = (parts: string[]) => parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : parts[0] ?? '';
const FINAL_EDIT = 'Final edit · ';
const finalEdit = (proposal: Proposal) => proposal.reason.startsWith(FINAL_EDIT);
const reasonOf = (proposal: Proposal) => finalEdit(proposal) ? proposal.reason.slice(FINAL_EDIT.length) : proposal.reason;
const noteState = (note: Note) => note.state === 'resolved' ? 'completed' : note.state;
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
const hash = (text: string) => {let value = 0; for (const char of text) value = (value * 31 + char.codePointAt(0)!) | 0; return (value >>> 0).toString(36);};

/** Who wrote a note: the translator, the editor's final pass, another agent, an import, or you. */
export function noteWho(note: Note): Who {
  if (note.actor === 'translator-ai') return 'translator';
  if (note.actor === 'completed-package-import') return 'imported';
  if (note.actor === 'agent') return note.tags?.includes('Final edit') ? 'editor' : 'agent';
  return 'you';
}

/** The change between two wordings, word by word: removed words struck through, new ones underlined. */
export function wordingChange(before: string, after: string) {
  const root = el('span', 'conv-change');
  if (!before || before === after) {root.textContent = after; return root;}
  const a = before.split(' '), b = after.split(' '), n = a.length, m = b.length;
  if (n * m > 250_000) {root.append(el('del', '', before), ' ', el('ins', '', after)); return root;}
  const lcs = Array.from({length: n + 1}, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const parts: Node[] = []; let i = 0, j = 0, removed: string[] = [], added: string[] = [];
  const flush = () => {
    if (removed.length) parts.push(el('del', '', removed.join(' ')));
    if (added.length) parts.push(el('ins', '', added.join(' ')));
    removed = []; added = [];
  };
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) {flush(); parts.push(document.createTextNode(a[i])); i++; j++;}
    else if (j < m && (i >= n || lcs[i][j + 1] >= lcs[i + 1][j])) added.push(b[j++]);
    else removed.push(a[i++]);
  }
  flush();
  parts.forEach((part, index) => {if (index) root.append(' '); root.append(part);});
  return root;
}

/** Offsets from the server count Unicode scalar values, not UTF-16 units. */
const scalars = (text: string) => Array.from(text);
function spanText(text: string, spans: {start: number; end: number}[]) {
  const chars = scalars(text);
  return spans.map(span => chars.slice(span.start, span.end).join('').trim()).filter(Boolean).join(' … ');
}
function applied(current: string, proposal: Proposal) {
  const chars = scalars(current);
  return chars.slice(proposal.start, proposal.end).join('') === proposal.old_text
    ? chars.slice(0, proposal.start).join('') + proposal.new_text + chars.slice(proposal.end).join('') : null;
}

interface Anchor {en?: string; bo?: string; whole?: boolean; label?: string; from?: string}
interface Message {key: string; who: Who; what?: string; meta?: string[]; time?: string; body: () => Node[]; replyTo?: Note}
interface Thread {
  key: string; open: boolean; created: string; order: number; anchor: Anchor;
  state: {text: string; tone?: 'you' | 'working'}; turn: 'you' | 'translator' | 'open' | null;
  messages: Message[]; signature: string; note?: ThreadNote; writing?: string;
}

/** A thread on screen. Its reply field and actions survive the updates that rewrite its messages. */
class ThreadView {
  readonly root = el('article', 'conv-thread');
  private head = el('div', 'conv-thread-head'); private body = el('div', 'conv-thread-body');
  private messages = el('div', 'conv-messages'); private foot = el('div', 'conv-thread-foot');
  private editBox = el('div'); private replyBox = el('div', 'conv-reply-box'); private actionsBox = el('div', 'conv-thread-actions'); private replying = el('p', 'conv-replying');
  private signature = ''; private expanded = false; private unfolded = false; private more = false; private busy = false; private deferred = false;
  private composer: ThreadComposer | null = null; private composerFor = ''; private replyParent: string | null = null; private editing: ThreadComposer | null = null;
  private shown = new Set<string>(); private nodes = new Map<string, HTMLElement>();
  thread: Thread;
  constructor(private owner: PassageConversation, thread: Thread) {
    this.thread = thread; this.root.dataset.thread = thread.key;
    this.foot.append(this.editBox, this.replyBox, this.actionsBox); this.body.append(this.messages, this.foot); this.root.append(this.head, this.body);
    this.messages.addEventListener('focusout', () => queueMicrotask(() => {
      if (this.deferred && !this.busy && !this.messages.contains(document.activeElement)) {this.deferred = false; this.update(this.thread, true);}
    }));
    this.update(thread, true);
  }
  update(thread: Thread, force = false) {
    const signature = thread.signature + (this.expanded ? ':x' : '') + (this.unfolded ? ':u' : '') + (this.more ? ':m' : '');
    if (!force && signature === this.signature) {this.thread = thread; return;}
    // A decision in progress, or focus on a message's control, keeps the messages still until the next update.
    if (!force && (this.busy || this.messages.contains(document.activeElement) && thread.open === this.thread.open)) {this.thread = thread; this.deferred = true; return;}
    this.deferred = false;
    this.thread = thread; this.signature = signature;
    this.root.dataset.state = thread.open ? 'open' : 'done'; this.root.dataset.turn = thread.turn ?? '';
    if (thread.note) {this.root.dataset.status = noteState(thread.note); this.root.dataset.assigned = thread.note.assigned_to ?? 'reviewer';}
    const anchor = anchorNode(thread.anchor, thread.open), state = el('span', 'conv-state', thread.state.text);
    if (thread.state.tone) state.dataset.tone = thread.state.tone;
    if (thread.open) {this.head.replaceChildren(anchor, state); this.body.hidden = false;}
    else {
      const line = button('', () => {this.expanded = !this.expanded; this.update(this.thread, true);}, 'conv-thread-line');
      line.setAttribute('aria-expanded', String(this.expanded)); line.append(anchor, state);
      this.head.replaceChildren(line); this.body.hidden = !this.expanded;
      if (!this.expanded) {this.dropComposer(); this.replyBox.replaceChildren(); return;}
    }
    this.renderMessages(thread); this.renderFoot(thread);
  }
  private renderMessages(thread: Thread) {
    const all = thread.messages, keep = new Set<number>([0]), seenAt = this.owner.seenAt, openedAt = this.owner.openedAt;
    const unseen = (message: Message) => !!seenAt && message.who !== 'you' && !!message.time && message.time > seenAt && message.time <= openedAt;
    for (let index = Math.max(0, all.length - 4); index < all.length; index++) keep.add(index);
    all.forEach((message, index) => {if (unseen(message)) keep.add(index);});
    const unfold = all.length <= 6 || this.unfolded;
    const nodes: Node[] = [], used = new Map<string, HTMLElement>(); let folded = 0, marked = false;
    const flush = () => {
      if (!folded) return;
      nodes.push(button(cap(counted(folded, 'earlier message', 'earlier messages')), () => {this.unfolded = true; this.update(this.thread, true);}, 'conv-fold'));
      folded = 0;
    };
    all.forEach((message, index) => {
      if (!unfold && !keep.has(index)) {folded++; return;}
      flush();
      if (!marked && unseen(message)) {nodes.push(el('p', 'conv-new', 'New since you last looked')); marked = true;}
      // A message that has not changed keeps its node, so a selection in it, or its place, survives the update.
      let node = this.nodes.get(message.key);
      if (!node) {
        node = this.messageNode(message);
        if (!this.shown.has(message.key) && message.time && message.time > openedAt) node.classList.add('conv-arrived');
      }
      this.shown.add(message.key); used.set(message.key, node); nodes.push(node);
    });
    flush();
    if (thread.writing) nodes.push(el('p', 'conv-writing', thread.writing));
    this.nodes = used;
    let previous: Node | null = null;
    for (const node of nodes) {
      const next: ChildNode | null = previous ? previous.nextSibling : this.messages.firstChild;
      if (next !== node) this.messages.insertBefore(node, next);
      previous = node;
    }
    while (previous ? previous.nextSibling : this.messages.firstChild) (previous ? previous.nextSibling! : this.messages.firstChild!).remove();
  }
  private messageNode(message: Message) {
    const node = el('div', 'conv-message'), head = el('p', 'conv-message-head');
    node.dataset.who = message.who; node.dataset.message = message.key;
    head.append(el('span', 'conv-who', names[message.who]));
    if (agents.has(message.who)) head.append(el('span', 'conv-ai', 'ai'));
    const parts = [message.what ? el('span', 'conv-what', message.what) : null, ...(message.meta ?? []).map(meta => el('span', 'conv-meta', meta))].filter(Boolean) as HTMLElement[];
    parts.forEach((part, index) => {head.append(index ? el('span', 'conv-sep', '·') : ' ', part);});
    // Answering one message in particular: its Reply sits on the message's own line, beside the time, until you need it.
    const note = message.replyTo, time = message.time ? timestamp(message.time, 'conv-time') : null;
    if (note && this.thread.open && this.thread.note) {
      const reply = button('Reply', () => this.replyTo(note), 'conv-reply');
      reply.setAttribute('aria-label', `Reply to ${names[noteWho(note)]}`); head.append(reply);
    }
    if (time) head.append(time);
    node.append(head, ...message.body());
    return node;
  }
  private dropComposer() {this.composer?.root.remove(); this.composer = null; this.composerFor = '';}
  private replyTo(note: Note) {
    if (!this.thread.note) return;
    this.replyParent = note.annotation_id; this.update(this.thread, true); this.composer?.focus();
  }
  private renderFoot(thread: Thread) {
    const note = thread.note;
    this.foot.hidden = !note;
    if (!note) {this.dropComposer(); this.editBox.replaceChildren(); this.replyBox.replaceChildren(); this.actionsBox.replaceChildren(); return;}
    const focused = this.actionsBox.contains(document.activeElement) ? document.activeElement?.getAttribute('aria-label') ?? document.activeElement?.textContent : null;
    // The edit and reply fields keep their place, so an update never takes the caret from someone writing.
    if (this.editing ? this.editBox.firstChild !== this.editing.root : this.editBox.firstChild) this.editBox.replaceChildren(...this.editing ? [this.editing.root] : []);
    const reply: Node[] = [];
    if (thread.open) {
      const parent = this.replyParent && this.owner.findNote(note.annotation_id, this.replyParent) || note;
      if (!this.composer || this.composerFor !== parent.annotation_id) {
        this.dropComposer(); this.composerFor = parent.annotation_id;
        this.composer = new ThreadComposer({projectId: this.owner.host.projectId, editionId: note.translation_edition_id ?? this.owner.host.editionId,
          libraryId: this.owner.host.libraryId, segmentId: note.segment_id, prepare: this.owner.host.prepare, sourceAnchor: this.owner.sourceAnchor,
          posted: async () => {if (this.replyParent) {this.replyParent = null; this.update(this.thread, true);} await this.owner.refreshNotes();}}, parent, undefined, 'conversation');
      }
      if (parent !== note) {
        this.replying.replaceChildren(`Replying to ${names[noteWho(parent)]} `, button('Cancel', () => {this.replyParent = null; this.update(this.thread, true); this.composer?.focus();}, 'conv-link'));
        reply.push(this.replying);
      }
      reply.push(this.composer.root);
    } else {this.replyParent = null; this.dropComposer();}
    if (reply.length !== this.replyBox.childNodes.length || reply.some((node, index) => this.replyBox.childNodes[index] !== node)) this.replyBox.replaceChildren(...reply);
    const actions = el('div', 'conv-actions'), assigned = note.assigned_to ?? 'reviewer', task = note.task, rows: Node[] = [];
    const act = (label: string, run: () => Promise<unknown>, className = 'conv-link') => {
      const control = button(label, async () => {
        if (this.busy) return; this.busy = true; actions.querySelectorAll('button').forEach(b => b.disabled = true);
        try {await run();} finally {this.busy = false; this.update(this.thread, true);}
      }, className);
      control.disabled = this.busy; return control;
    };
    if (thread.open) {
      if (!this.owner.sourceAnchor) {
        const ask = act('Ask the translator', () => this.owner.changeNote(note, {assigned_to: assigned === 'translator' ? 'reviewer' : 'translator'}), 'conv-toggle');
        ask.setAttribute('aria-pressed', String(assigned === 'translator'));
        actions.append(ask);
      }
      actions.append(act('Resolve', () => this.owner.changeNote(note, {state: 'completed'})));
      if (!this.owner.sourceAnchor) {
        if (task && ['queued', 'running'].includes(task.state)) actions.append(act('Pause the translator', () => this.owner.pauseTask(task.id)));
        else if (task && assigned === 'translator' && ['paused', 'failed', 'blocked', 'cancelled'].includes(task.state)) actions.append(act('Try again', () => this.owner.retryNote(note)));
      }
    } else actions.append(act('Reopen', () => this.owner.changeNote(note, {state: 'open'})));
    const toggle = button(this.more ? 'Less' : 'More', () => {this.more = !this.more; this.update(this.thread, true);}, 'conv-link conv-more');
    toggle.setAttribute('aria-expanded', String(this.more)); actions.append(toggle);
    if (this.owner.hasMoreComments(note.annotation_id)) actions.append(act('Load more replies', () => this.owner.loadMoreComments(note.annotation_id)));
    if (task?.error && thread.open && assigned === 'translator') rows.push(el('p', 'conv-error', task.error.message));
    rows.push(actions);
    if (this.more) {
      const extra = el('div', 'conv-actions conv-extra');
      extra.append(button('Edit note', () => this.edit(note), 'conv-link'), button('Note history', () => postHistory(this.owner.host.projectId, note), 'conv-link'));
      const tools = (this.owner.host as Partial<ConversationHost>).notes;
      if (tools && !this.owner.sourceAnchor) {
        extra.append(button('Edit note details', () => tools.edit(note), 'conv-link'), button('Reattach to the selected text', () => tools.reattach(note), 'conv-link'));
        note.variants.forEach((variant, index) => extra.append(button(`Apply ${variant.witness || 'variant'} reading`, () => tools.variant(note, index), 'conv-link')));
      }
      if (thread.open) extra.append(button('Close without resolving…', () => closeReasonDialog(async reason => {
        return this.owner.changeNote(note, {state: 'closed', reason}, note.entity_version);
      }), 'conv-link'));
      if (thread.open && !this.owner.sourceAnchor && assigned !== 'unassigned') extra.append(act('Unassign', () => this.owner.changeNote(note, {assigned_to: 'unassigned'})));
      rows.push(extra);
    }
    this.actionsBox.replaceChildren(...rows);
    if (focused) [...this.actionsBox.querySelectorAll<HTMLElement>('button')].find(b => (b.getAttribute('aria-label') ?? b.textContent) === focused)?.focus({preventScroll: true});
  }
  private edit(note: ThreadNote) {
    if (this.editing) {this.editing.root.remove(); this.editing = null; this.update(this.thread, true); return;}
    const editor = new ThreadComposer({projectId: this.owner.host.projectId, editionId: note.translation_edition_id ?? this.owner.host.editionId,
      libraryId: this.owner.host.libraryId, segmentId: note.segment_id, prepare: this.owner.host.prepare,
      sourceAnchor: this.owner.sourceAnchor, posted: () => this.owner.refreshNotes()}, undefined, note);
    editor.root.addEventListener('thread:edited', () => {this.editing?.root.remove(); this.editing = null; void this.owner.refreshNotes();});
    this.editing = editor; this.update(this.thread, true); editor.focus();
  }
  focusComposer() {this.composer?.focus();}
  dispose() {this.dropComposer(); this.editing?.root.remove(); this.root.remove();}
}

function anchorNode(anchor: Anchor, open: boolean) {
  const node = el('span', 'conv-anchor');
  if (anchor.label) {node.append(el('span', 'conv-anchor-label', anchor.label)); return node;}
  if (anchor.whole || !anchor.en && !anchor.bo) {node.append(el('span', 'conv-whole', 'On the whole passage')); return node;}
  if (!open && anchor.from !== undefined && anchor.en !== undefined) {node.append(el('del', '', anchor.from), ' ', anchor.en); return node;}
  if (anchor.en) node.append(`“${anchor.en}”`);
  if (anchor.bo) {const bo = el('span', 'conv-bo', anchor.bo); bo.lang = 'bo'; node.append(bo);}
  return node;
}
const prose = (text: string, className = 'conv-body') => el('div', className, text);

export class PassageConversation {
  readonly root = el('section', 'conversation');
  readonly seenAt: string; readonly openedAt = new Date().toISOString();
  private overview = el('p', 'conv-overview'); private composer: ThreadComposer;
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
      details: 'notes' in host && host.notes ? (type, body) => (host as ConversationHost).notes.edit(undefined, undefined, {type, body}) : undefined}, undefined, undefined, 'conversation');
    this.composer.root.classList.add('conv-start');
    this.problem.hidden = true; this.problem.setAttribute('role', 'status'); this.doneGroup.hidden = true;
    this.overflow.hidden = true;
    this.wordDraftOffer.hidden = true;
    this.root.append(this.composer.root, this.problem, this.empty, this.openList, this.doneGroup, this.doneList, this.overflow);
    if ('currentPassage' in host) {
      this.external = new ExternalReviewPane(host.editionId, host.segmentId, host.currentPassage);
      const tools = el('div', 'conv-tools'), references = button('References', () => host.references(), 'conv-link');
      tools.append(button('All project notes', () => host.allNotes(), 'conv-link'), references);
      this.root.prepend(this.overview, this.wordDraftOffer);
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
  focusComposer() {this.composer.focus();}
  /** Shows a note's thread, once it has loaded. */
  show(noteId: string) {this.reveal = noteId; this.revealNow();}
  findNote(rootId: string, id: string) {
    if (rootId === id) return this.notes.find(note => note.annotation_id === id);
    return this.comments.get(rootId)?.entries.find(note => note.annotation_id === id);
  }
  dispose() {
    this.alive = false; clearTimeout(this.timer); this.external?.dispose();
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

  /* The threads, from the passage's state, its history and its notes. */
  private current() {return this.state?.draft?.text ?? this.state?.head?.target_text ?? '';}
  private tibetan(ids: number[]) {
    const tokens = this.state?.source_tokens?.tokens ?? [], wanted = new Set(ids);
    return tokens.filter(token => wanted.has(token.token_id)).sort((a, b) => a.start - b.start).map(token => token.text).join('').trim();
  }
  /** AI review rounds, oldest first: a review carried to a later revision without change is the same round. */
  private rounds() {
    const rounds: {review: Review; revision: Revision}[] = [];
    for (const revision of this.revisions) for (const review of revision.reviews) {
      if (review.reviewer_kind === 'ai' && !review.reused_from_review_id) rounds.push({review, revision});
    }
    return rounds;
  }
  private roundOf(review: Review) {
    const index = this.rounds().findIndex(round => round.review.review_event_id && round.review.review_event_id === (review.reused_from_review_id ?? review.review_event_id));
    return index < 0 ? this.rounds().length || 1 : index + 1;
  }
  private fixActive() {return ['queued', 'running', 'paused', 'blocked', 'failed'].includes(this.state?.fix?.state ?? '');}
  private fixWords() {
    const fix = this.state?.fix; if (!fix || !this.fixActive()) return null;
    if (fix.state === 'paused') return 'Revision paused';
    if (fix.state === 'blocked' || fix.state === 'failed') return 'Revision stopped';
    return fix.stage === 'fix_review' ? 'Reviewer checking…' : 'Translator revising…';
  }
  /** Who made a revision, and what they did, read from its origin (and, for an agent's, from the review before it). */
  private revisedBy(revision: Revision, previous: Revision | undefined): [Who, string] {
    const afterReview = previous?.reviews.some(review => review.reviewer_kind === 'ai' && review.outcome !== 'pass');
    // Imported English is accepted exactly as delivered; only its word links are the model's.
    if (revision.imported) return ['import', `supplied this English unchanged (${revision.imported.source_pair_id}); ${revision.imported.alignment_model ? `word links by ${revision.imported.alignment_model}` : 'accepted without word links'}`];
    switch (revision.origin) {
      case 'ai': return ['translator', previous ? 'made a new draft' : 'made the first draft'];
      case 'ai_annotation': return ['translator', 'revised the wording in a thread'];
      case 'agent': return afterReview ? ['translator', 'revised the wording'] : ['agent', previous ? 'revised the wording' : 'supplied the first draft'];
      case 'accepted_suggestion': return [byWho(revision.by), 'took a suggested wording'];
      case 'memory_reuse': return this.state?.memory?.carried.revision?.record_id === revision.pair_revision_id
        ? ['memory', 'carried the wording forward from the earlier source'] : ['memory', previous ? 'supplied a reused wording' : 'supplied the first draft'];
      default: return ['you', previous ? 'edited the wording' : 'wrote the first draft'];
    }
  }
  private threads(): Thread[] {
    if (!this.state) return this.notes.map(note => this.noteThread(note, false));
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
    // The current review's findings. A superseded review's stay readable as history; a suggestion it made stays decidable on its own.
    const reviews = state.reviews as unknown as Review[];
    reviews.forEach((review, r) => {
      const past = !!review.superseded;
      const who: Who = review.reviewer_kind === 'ai' ? 'reviewer' : 'you', round = review.reviewer_kind === 'ai' ? this.roundOf(review) : 0;
      const outcome = review.outcome === 'pass' ? 'passed it' : review.outcome === 'uncertain' ? 'is uncertain' : 'asks for a change';
      const meta = round ? [`round ${spell(round)}`] : [];
      // What the review was made under, said once, on its first message.
      const collections = (review.policy_collections ?? []).map(c => `${c.name} · r${c.revision}`).join(', ');
      const under = () => [...review.policy_outdated ? [el('p', 'conv-aside', 'Reviewed under earlier glossary or guideline instructions.')] : [],
        ...collections ? [el('p', 'conv-aside', `Reviewed with ${collections}.`)] : []];
      const findings = review.findings.length ? review.findings : review.outcome === 'pass' ? [] : [null];
      findings.forEach((finding, index) => {
        const proposal = finding?.suggestion && !past ? state.proposals.find(p => !matched.has(p.proposal_id) && p.reason === finding.note && p.new_text === finding.suggestion
          && (finding.target_spans.length !== 1 || p.start === finding.target_spans[0].start && p.end === finding.target_spans[0].end)) : undefined;
        if (proposal) matched.add(proposal.proposal_id);
        const taken = proposal?.state === 'accepted', key = `finding:${review.review_event_id ?? r}:${index}`, version = `${proposal?.state ?? ''}:${hash(current)}:${hash(JSON.stringify([finding, review.outcome, meta, collections, review.policy_outdated]))}:${ready}:${fixing ?? ''}`;
        threads.push({key, open: !past, created: review.created_at ?? head?.created_at ?? '', order: index,
          anchor: finding ? {en: head ? spanText(head.target_text, finding.target_spans) || undefined : undefined, bo: this.tibetan(finding.source_token_ids) || undefined} : {whole: true},
          state: past ? {text: 'Superseded by a later review'} : taken && !fixing && !ready ? {text: 'Wording taken'} : openState(), turn: past ? null : settledTurn(taken ? null : 'you'),
          signature: JSON.stringify([finding, review.outcome, meta, proposal, ready, fixing, current, past]),
          messages: [{key: `${key}:m:${version}`, who, what: index === 0 || !finding ? outcome : undefined, meta: [...meta, ...finding?.code ? [humanize(finding.code)] : []], time: review.created_at,
            body: () => [prose(finding?.note || (review.outcome === 'uncertain' ? 'The reviewer could not settle this passage.' : 'The reviewer asks for changes.')), ...index === 0 ? under() : [],
              ...proposal ? [proposalNode(proposal, false)] : finding?.suggestion ? [el('p', 'conv-aside', `Suggested: ${finding.suggestion}`)] : []]}]});
      });
    });
    // The translator's own uncertainty, kept with the accepted revision.
    (head?.translation_issues ?? []).forEach((issue, index) => {
      const key = `issue:${head!.revision}:${index}`;
      threads.push({key, open: true, created: head!.created_at, order: 100 + index, anchor: {bo: this.tibetan(issue.source_token_ids) || undefined, whole: !issue.source_token_ids.length},
        state: openState(), turn: settledTurn('you'), signature: JSON.stringify([issue, ready, fixing]),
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
    // Earlier rounds, each told from the finding to the revision and the next review. A suggestion made in a round that
    // a later revision answered belongs to that round's thread, not to the open ones.
    const rounds = this.rounds(), carried = new Set(reviews.map(review => review.reused_from_review_id).filter(Boolean));
    rounds.forEach(({review, revision}, index) => {
      if (!head || revision.revision >= head.revision || review.outcome === 'pass' || carried.has(review.review_event_id)) return;
      const at = this.revisions.indexOf(revision), next = this.revisions[at + 1], key = `round:${review.review_event_id ?? index}`;
      const verdict = next?.reviews.find(r => r.reviewer_kind === 'ai');
      const [who, what] = next ? this.revisedBy(next, revision) : ['you' as Who, ''];
      const offered = review.findings.map(finding => finding.suggestion ? state.proposals.find(p => !matched.has(p.proposal_id) && p.reason === finding.note
        && p.new_text === finding.suggestion && (p.base_revision ?? revision.revision) <= revision.revision) : undefined);
      offered.forEach(proposal => {if (proposal) matched.add(proposal.proposal_id);});
      const messages: Message[] = [{key: key + ':review', who: 'reviewer', what: review.outcome === 'uncertain' ? 'was uncertain' : 'asked for changes', meta: [`round ${spell(index + 1)}`],
        time: review.created_at, body: () => review.findings.length ? review.findings.map((finding, f) => {
          const quoted = spanText(revision.target_text, finding.target_spans), node = el('div', 'conv-body');
          if (quoted) node.append(el('span', 'conv-quote', `“${quoted}” `)); node.append(finding.note);
          const proposal = offered[f];
          if (finding.suggestion) node.append(el('span', 'conv-quote', ` Suggested “${finding.suggestion}”${proposal?.state === 'accepted' ? (takerOf(proposal) ? `, which ${takerOf(proposal)} took` : ', which was taken (who took it was not recorded)') : proposal?.state === 'declined' ? ', which you kept out' : ''}.`));
          return node;
        }) : [prose('No finding was recorded.')]}];
      if (next) messages.push({key: key + ':revision', who, what, time: next.created_at, body: () => {
        const node = el('div', 'conv-body conv-revision'); node.append(wordingChange(revision.target_text, next.target_text)); return [node];
      }});
      if (next && verdict) messages.push({key: key + ':verdict', who: 'reviewer', what: verdict.outcome === 'pass' ? 'passed it' : verdict.outcome === 'uncertain' ? 'was uncertain' : 'asked for more changes',
        meta: [`round ${spell(index + 2)}`], time: verdict.created_at, body: () => []});
      threads.push({key, open: false, created: review.created_at ?? revision.created_at, order: 0, signature: JSON.stringify([review, next?.revision, verdict?.outcome, offered.map(p => p?.state)]),
        anchor: {label: `Round ${spell(index + 1)} · ${counted(review.findings.length || 1, 'point', 'points')}`},
        state: {text: next ? who === 'unattributed' ? 'Changed; who changed it was not recorded' : `${names[who]} ${who === 'you' ? 'changed it' : 'revised it'}` : 'Superseded'}, turn: null, messages});
    });
    // Suggestions that no finding names: the editor's final pass, research and external review corrections.
    for (const proposal of state.proposals) {
      if (matched.has(proposal.proposal_id)) continue;
      const editor = finalEdit(proposal), settled = proposal.state === 'accepted' || proposal.state === 'declined', key = `proposal:${proposal.proposal_id}`;
      const whole = proposal.start === 0 && proposal.old_text === (head?.target_text ?? proposal.old_text);
      threads.push({key, open: !settled, created: proposal.created_at ?? '', order: 300, signature: JSON.stringify([proposal, ready, fixing, current]),
        anchor: settled ? (whole ? {label: editor ? 'The editor’s final pass' : 'A suggested wording'} : {from: proposal.old_text, en: proposal.new_text}) : whole ? {whole: true} : {en: proposal.old_text},
        state: settled ? {text: proposal.state === 'accepted' ? 'Wording taken' : 'Kept the earlier wording'} : openState(proposal.created_at), turn: settled ? null : settledTurn('you', proposal.created_at),
        messages: [{key: `${key}:m:${proposal.state}:${hash(current)}`, who: editor ? 'editor' : 'agent', what: editor ? 'suggests a final wording' : 'suggests a wording', time: proposal.created_at,
          body: () => [...reasonOf(proposal) ? [prose(reasonOf(proposal))] : [], proposalNode(proposal, editor)]}]});
    }
    // Translation memory: where the wording came from across a source correction, and earlier English offered here.
    const memory = state.memory;
    for (const kind of ['revision', 'draft'] as const) {
      const carried = memory?.carried[kind];
      if (!carried) continue;
      const key = `memory:carried:${carried.record_id}`;
      threads.push({key, open: false, created: carried.created_at, order: 400, signature: JSON.stringify([carried, ready]),
        anchor: {label: kind === 'revision' ? 'Carried from the earlier source' : 'Working draft carried from the earlier source'},
        state: {text: carried.current ? 'Kept unchanged' : 'Revised since'}, turn: null,
        messages: [{key: `${key}:m`, who: 'memory', time: carried.created_at,
          what: kind === 'revision' ? 'carried the accepted wording forward' : 'carried the working draft forward',
          body: () => this.carriedNodes(carried)}]});
    }
    for (const suggestion of memory?.suggestions ?? []) {
      const key = `memory:suggestion:${suggestion.record_id}`;
      threads.push({key, open: !suggestion.current, created: memory!.carried.revision?.created_at ?? '', order: 410,
        anchor: {label: 'Earlier English for this passage'}, turn: null,
        state: suggestion.current ? {text: 'Same as the current wording'} : {text: 'Offered'},
        signature: JSON.stringify([suggestion, memory!.reason, current, ready]),
        messages: [{key: `${key}:m:${hash(current)}`, who: 'memory', what: 'offers the earlier wording', meta: [suggestion.edition_name],
          body: () => this.suggestionNodes(memory!, suggestion, current)}]});
    }
    // Notes and their comments.
    for (const note of this.notes) threads.push(this.noteThread(note, covered(note.created_at ?? note.updated_at)));
    return threads;
  }
  private noteThread(note: ThreadNote, ready: boolean): Thread {
    const comments = this.comments.get(note.annotation_id)?.entries ?? [], status = noteState(note), who = noteWho(note);
    const assigned = note.assigned_to ?? 'reviewer', task = note.task, last = comments.at(-1) ?? note;
    const writing = status === 'open' && assigned === 'translator' && !!task && ['queued', 'running'].includes(task.state);
    let state: Thread['state'], turn: Thread['turn'];
    if (status === 'closed') {state = {text: 'Closed'}; turn = null;}
    else if (status === 'completed') {state = {text: 'Resolved'}; turn = null;}
    else if (ready) {state = {text: ACKNOWLEDGED}; turn = null;}
    else if (writing) {state = {text: 'Translator writing…', tone: 'working'}; turn = 'translator';}
    else if (assigned === 'translator' && task && ['paused', 'blocked', 'failed', 'cancelled'].includes(task.state)) {state = {text: task.state === 'paused' ? 'Translator paused' : 'Translator stopped', tone: 'you'}; turn = 'you';}
    else if (assigned === 'translator') {state = noteWho(last) === 'translator' ? {text: 'Your turn', tone: 'you'} : {text: 'Waiting for the translator'}; turn = noteWho(last) === 'translator' ? 'you' : 'translator';}
    else if (noteWho(last) !== 'you') {state = {text: 'Your turn', tone: 'you'}; turn = 'you';}
    else {state = {text: 'Open'}; turn = 'open';}
    let body = note.body, anchor: Anchor = note.anchor_text ? (note.anchor_side === 'source' ? {bo: note.anchor_text} : {en: note.anchor_text})
      : this.sourceAnchor ? {label: 'Insertion point'} : {whole: true};
    const quoted = who === 'editor' ? /^“([^”]+)”\n\n([\s\S]+)$/.exec(note.body) : null;
    if (quoted) {anchor = {en: quoted[1]}; body = quoted[2];}
    const rootMessage: Message = {key: `note:${note.annotation_id}:${note.entity_version}:${hash(JSON.stringify([note.body, note.body_marks, note.state, note.closure_reason, note.assigned_to, note.anchor_status]))}`, who, time: note.created_at ?? note.updated_at,
      what: who === 'editor' ? 'asks before the final pass' : undefined,
      meta: [...who === 'you' && assigned === 'translator' ? ['to the translator'] : [], ...note.segment_id === null ? ['project-wide'] : [], ...note.anchor_status === 'unresolved' ? ['on an earlier wording'] : []],
      body: () => {
        const nodes: Node[] = [renderNoteBody({...note, body}, 'conv-body')];
        if (note.raw_apparatus) {const raw = el('p', 'conv-body conv-bo', note.raw_apparatus); raw.lang = 'bo'; nodes.push(raw);}
        if (note.reference) {
          const reference = el('details', 'conv-details'); reference.append(el('summary', '', 'Reference · ' + (note.reference.title || 'Earlier text')),
            el('p', 'conv-aside', [note.reference.author, note.reference.locator].filter(Boolean).join(' · ')), el('blockquote', 'conv-body', note.reference.passage));
          nodes.push(reference);
        }
        if (note.variants?.length) {
          const variants = el('details', 'conv-details'); variants.append(el('summary', '', 'Variant readings'));
          for (const variant of note.variants) {const reading = el('p', 'conv-body conv-bo', variant.reading); reading.lang = 'bo'; variants.append(el('small', 'conv-aside', variant.witness + ' · ' + variant.locator), reading);}
          nodes.push(variants);
        }
        if (status === 'closed' && note.closure_reason) nodes.push(el('p', 'conv-aside', `Closed: ${note.closure_reason}`));
        return nodes;
      }};
    const messages = [rootMessage, ...comments.map((comment): Message => {
      const by = noteWho(comment), result = comment.translator_result;
      const offerWord = this.canPreviewNoteInWord(comment);
      const parent = comment.parent_annotation_id && comment.parent_annotation_id !== note.annotation_id ? comments.find(c => c.annotation_id === comment.parent_annotation_id) : undefined;
      return {key: `note:${comment.annotation_id}:${comment.entity_version}${offerWord ? ':word' : ''}`, who: by, time: comment.created_at ?? comment.updated_at, replyTo: comment,
        what: result ? (result.applied ? 'revised the working draft' : result.stale ? 'replied, without changing the draft' : 'replied') : undefined,
        meta: parent ? [`to ${names[noteWho(parent)]}`] : [],
        body: () => {
          const nodes: Node[] = [renderNoteBody(comment, 'conv-body')];
          if (result && (result.applied || result.proposed_after !== undefined && result.proposed_after !== result.captured_before)) {
            const change = el('div', 'conv-body conv-revision'); change.append(wordingChange(result.captured_before ?? result.before, result.proposed_after ?? result.after));
            nodes.push(change, el('p', 'conv-aside', result.applied ? 'Saved as a working draft, not yet accepted.' : 'Not applied: the passage changed first.'));
            if (offerWord) nodes.push(this.wordDraftControl(comment.annotation_id));
          }
          return nodes;
        }};
    })];
    return {key: `note:${note.annotation_id}`, open: status === 'open', created: note.created_at ?? note.updated_at, order: 0, anchor, state, turn, note, messages,
      writing: writing ? 'The translator is writing…' : undefined,
      signature: JSON.stringify([note, messages.map(message => message.key), this.comments.get(note.annotation_id)?.nextAfter, ready, state])};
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
  /** What a carried wording kept, from where, and what Kanava checked before keeping it. */
  private carriedNodes(carried: CarriedRecord) {
    const origin = carried.origin, counts = carried.carried;
    const from = origin.kind === 'pair_revision' ? `${origin.edition_name}, revision ${origin.revision}` : `the working draft in ${origin.edition_name}`;
    const nodes: Node[] = [prose(`From ${from}, passage ${origin.segment_id} of the earlier source. The correction left the Tibetan, its neighbouring passages, the glossary and guidelines, the language and the edition’s purpose unchanged.`)];
    if (carried.policy_current === false) nodes.push(el('p', 'conv-aside', carried.policy_current_when_carried === false
      ? 'It was translated under earlier glossary or guideline instructions, as before the correction. Check it against the current ones.'
      : 'The glossary or guidelines have changed since it was carried. Check it against the current ones.'));
    const kept = [counts.alignment_groups ? counted(counts.alignment_groups, 'alignment group', 'alignment groups') : '',
      counts.marks ? counted(counts.marks, 'mark', 'marks') : '', counts.translation_issues ? counted(counts.translation_issues, 'translator’s note', 'translator’s notes') : ''].filter(Boolean);
    if (kept.length) nodes.push(el('p', 'conv-aside', `Kept ${list(kept)}, checked again against the corrected source.`));
    if (origin.human_ready_revision) nodes.push(el('p', 'conv-aside', 'It was marked Ready in the earlier edition. Ready does not carry over: mark it here once it has been checked.'));
    return nodes;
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

  /* Where the passage stands, in a sentence or two. */
  private overviewText() {
    if (!this.state) return '';
    const state = this.state, head = state.head, revisions = this.revisions, rounds = this.rounds();
    if (!head) {
      const carried = state.memory?.carried.draft;
      // Word links that travelled with the draft were checked again against the corrected source; only a draft without
      // them still needs aligning.
      if (carried?.current) return `The translation memory carried this working draft forward from ${carried.origin.edition_name}. ${carried.carried.alignment_groups && state.draft?.alignment_valid ? 'Its word links were checked again; it is waiting to be accepted.' : 'It is waiting to be aligned and accepted.'}`;
      return state.draft?.text ? 'A working draft is waiting to be accepted. Nothing has been reviewed yet.'
        : state.memory?.suggestions.length ? 'Not translated yet. The earlier English is offered below.' : 'Not translated yet.';
    }
    const first = revisions[0] ?? head, parts: string[] = [];
    const [who, what] = this.revisedBy(first as Revision, undefined);
    parts.push(who === 'you' ? `you ${what}` : who === 'unattributed' ? `someone not recorded ${what}` : `the ${names[who].toLowerCase()} ${what}`);
    if (rounds.length) parts.push(rounds.length === 1 ? 'the reviewer reviewed it once' : `the reviewer reviewed it in ${spell(rounds.length)} rounds`);
    const since = revisions.slice(1), tally = (test: (revision: Revision) => boolean) => since.filter(test).length;
    const fixes = tally(revision => this.revisedBy(revision, revisions[revisions.indexOf(revision) - 1])[0] === 'translator');
    const edits = tally(revision => revision.origin === 'human');
    const takenBy = (who: Who) => tally(revision => revision.origin === 'accepted_suggestion' && byWho(revision.by) === who);
    const taken = takenBy('you'), agentTaken = takenBy('agent'), unattributedTaken = takenBy('unattributed');
    if (fixes) parts.push(`the translator revised it ${times(fixes)}`);
    if (agentTaken) parts.push(`the agent took ${counted(agentTaken, 'suggested wording', 'suggested wordings')}`);
    if (taken) parts.push(`you took ${counted(taken, 'suggested wording', 'suggested wordings')}`);
    if (unattributedTaken) parts.push(`${counted(unattributedTaken, 'suggested wording was', 'suggested wordings were')} taken without a recorded taker`);
    if (edits) parts.push(`you edited it ${times(edits)}`);
    const sentences = [cap(list(parts)) + '.'];
    const latest = [...state.reviews as unknown as Review[]].reverse().find(review => review.reviewer_kind === 'ai');
    const fixing = this.fixWords();
    if (state.ready) sentences.push(state.needs_policy_review ? 'You marked it Ready; the glossary or guidelines have changed since.' : 'You marked it Ready.');
    else if (fixing) sentences.push(fixing.startsWith('Reviewer') ? 'The reviewer is checking the revision now.' : fixing.startsWith('Translator') ? 'The translator is revising it now.' : `${fixing}.`);
    else if (latest) {
      const n = latest.findings.length;
      sentences.push(latest.outcome === 'pass' ? 'The latest review passed.' : latest.outcome === 'uncertain' ? `The reviewer is uncertain${n ? ` about ${counted(n, 'point', 'points')}` : ''}.`
        : `The latest review asks for changes${n ? ` in ${counted(n, 'place', 'places')}` : ''}.`);
    } else if (rounds.length) sentences.push('The current wording has not been reviewed yet.');
    else sentences.push('It has not been reviewed yet.');
    if (!state.ready && latest?.policy_outdated) sentences.push('That review was made under earlier glossary or guideline instructions.');
    if (!state.ready && state.memory?.carried.revision?.current && state.memory.carried.revision.origin.human_ready_revision) sentences.push('Ready in the earlier edition does not carry over.');
    const editor = state.proposals.filter(p => finalEdit(p));
    if (editor.some(p => p.state === 'pending')) sentences.push('The editor suggests a final wording.');
    else if (editor.some(p => p.state === 'accepted')) sentences.push('You took the editor’s final wording.');
    if (state.draft && state.draft.text !== head.target_text) sentences.push('The working draft differs from the accepted wording.');
    return sentences.join(' ');
  }
  private colophonNodes() {
    const rounds = this.rounds().length, parts = ['translated'];
    if (rounds) parts.push(rounds === 1 ? 'reviewed once' : `reviewed in ${spell(rounds)} rounds`);
    if (this.state?.proposals.some(p => finalEdit(p) && p.state === 'accepted')) parts.push('given a final edit');
    if (this.notes.some(note => noteWho(note) === 'you')) parts.push('settled with you');
    const open = [...this.views.values()].filter(view => view.thread.open && view.thread.state.text === ACKNOWLEDGED).length;
    return [el('span', 'conv-mark'), el('p', 'conv-colophon-head', 'You marked it Ready.'),
      el('p', '', cap(list(parts)) + '.' + (open ? ` ${cap(counted(open, 'open thread', 'open threads'))} acknowledged.` : ''))];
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
    this.doneGroup.hidden = !done.length; this.overflow.hidden = !this.moreNotes;
    this.empty.hidden = !!threads.length || !!this.sourceAnchor;
    this.empty.textContent = this.state?.head ? 'Nothing has been raised on this passage.' : 'Nothing has been said about this passage yet.';
    this.overview.textContent = this.overviewText();
    this.renderWordDraftOffer();
    this.colophon.hidden = !this.state?.ready; if (this.state?.ready) this.colophon.replaceChildren(...this.colophonNodes());
    const turns = (turn: Thread['turn']) => open.filter(thread => thread.turn === turn).length;
    if ('summarized' in this.host) this.host.summarized({editionId: this.host.editionId, segmentId: this.host.segmentId, yours: turns('you'), translator: turns('translator'), open: turns('open'),
      writing: open.some(thread => !!thread.writing)});
    // Only what was on screen counts as seen.
    if (!this.root.closest('[hidden], [inert]')) try {localStorage.setItem(this.seenKey, new Date().toISOString());} catch {/* Seen marks are a convenience. */}
    this.revealNow();
  }
  private revealNow() {
    if (!this.reveal) return;
    const view = this.views.get(`note:${this.reveal}`); if (!view) return;
    this.reveal = ''; view.root.scrollIntoView({block: 'nearest'});
    view.root.animate({backgroundColor: ['var(--selected)', 'transparent']}, motion('slow'));
  }
}
