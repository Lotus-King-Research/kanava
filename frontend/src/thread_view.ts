import {api, button, dialog, el} from './client';
import {timestamp} from './dates';
import {FORMER_COLLABORATOR, assignmentLabel, personName} from './labels';
import {renderNoteBody} from './note_body';
import {ThreadComposer, type NoteAnchor, type SourceNoteAnchor} from './thread_composer';
import {noteTypes, type Note, type NoteTools} from './editorial';

/** One thread, wherever it shows: a passage's Review tab (passage_conversation.ts) and the project's Notes
 * (note_threads.ts) draw a note the same way, with the same words, the same actions and the same composer. Who wrote
 * each message is named once, here: the person using Kanava is You; another person of a shared project goes by their
 * username (#400); Translator, Reviewer and Editor are the AI roles. */

interface Task {
  id: string;
  state: string;
  error: {code: string; message: string} | null;
  updated_at: string;
}
export interface ThreadNote extends Note {
  reply_count: number;
  task: Task | null;
  activity?: string;
  created_at?: string;
  edition_name?: string;
  depth?: number;
  cursor?: number;
  translator_result?: {
    applied: boolean;
    stale: boolean;
    before: string;
    after: string;
    captured_before?: string;
    proposed_after?: string;
    draft_sequence: number | null;
    outcome: string;
  };
}

export type Who =
  | 'you'
  | 'person'
  | 'translator'
  | 'reviewer'
  | 'editor'
  | 'agent'
  | 'checks'
  | 'memory'
  | 'imported'
  | 'import'
  | 'unattributed';
export const names: Record<Who, string> = {
  you: 'You',
  person: FORMER_COLLABORATOR,
  translator: 'Translator',
  reviewer: 'Reviewer',
  editor: 'Editor',
  agent: 'Agent',
  checks: 'Checks',
  memory: 'Translation memory',
  imported: 'Imported evidence',
  import: 'Import',
  unattributed: 'Unattributed'
};
export const agents = new Set<Who>(['translator', 'reviewer', 'editor', 'agent']);
/** Another person of a shared project, by the username the server gives; one who can no longer open the project is a
 * former collaborator (labels.ts). */
export {personName};
/** Who acted, as a sentence names them (`start`: at its start): the server names another person (`*_username`),
 * otherwise it was you. A username is written as it is, never capitalised. */
export const actorInSentence = (username: string | null | undefined, start = false) =>
  username === undefined
    ? start
      ? 'You'
      : 'you'
    : (username ?? (start ? 'A former collaborator' : 'a former collaborator'));

/** A point's Keep the wording, marked as the decline of a suggestion inside the point, which ⌘⌥N presses (main.ts). */
const declines = (control: HTMLButtonElement) => {
  control.dataset.decision = 'decline';
  return control;
};

const NUMBERS = [
  'no',
  'one',
  'two',
  'three',
  'four',
  'five',
  'six',
  'seven',
  'eight',
  'nine',
  'ten',
  'eleven',
  'twelve'
];
export const spell = (n: number) => NUMBERS[n] ?? String(n);
export const counted = (n: number, one: string, many: string) => `${spell(n)} ${n === 1 ? one : many}`;
export const cap = (text: string) => (text ? text[0].toUpperCase() + text.slice(1) : text);
export const list = (parts: string[]) =>
  parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : (parts[0] ?? '');
export const hash = (text: string) => {
  let value = 0;
  for (const char of text) value = (value * 31 + char.codePointAt(0)!) | 0;
  return (value >>> 0).toString(36);
};
export const noteState = (note: Note) => (note.state === 'resolved' ? 'completed' : note.state);
export const prose = (text: string, className = 'conv-body') => el('div', className, text);
export const ACKNOWLEDGED = 'Acknowledged at Ready';

/** Who wrote a note: the translator, the editor's final pass, another agent, an import, another person, or you. */
export function noteWho(note: Note): Who {
  if (note.actor === 'translator-ai') return 'translator';
  if (note.actor === 'completed-package-import') return 'imported';
  if (note.actor === 'agent') return note.tags?.includes('Final edit') ? 'editor' : 'agent';
  return note.author_username !== undefined ? 'person' : 'you';
}
/** A note's writer as its header names them. */
export const noteName = (note: Note) =>
  noteWho(note) === 'person' ? personName(note.author_username) : names[noteWho(note)];
/** Whom a note is with, as the history of its assignments names it. */
const withWhom = (note: Note) => assignmentLabel(note.assigned_to);
const stateNames: Record<string, string> = {open: 'Open', completed: 'Resolved', closed: 'Closed'};

/** The change between two wordings, word by word: removed words struck through, new ones underlined. */
export function wordingChange(before: string, after: string) {
  const root = el('span', 'conv-change');
  if (!before || before === after) {
    root.textContent = after;
    return root;
  }
  const a = before.split(' '),
    b = after.split(' '),
    n = a.length,
    m = b.length;
  if (n * m > 250_000) {
    root.append(el('del', '', before), ' ', el('ins', '', after));
    return root;
  }
  const lcs = Array.from({length: n + 1}, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const parts: Node[] = [];
  let i = 0,
    j = 0,
    removed: string[] = [],
    added: string[] = [];
  const flush = () => {
    if (removed.length) parts.push(el('del', '', removed.join(' ')));
    if (added.length) parts.push(el('ins', '', added.join(' ')));
    removed = [];
    added = [];
  };
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) {
      flush();
      parts.push(document.createTextNode(a[i]));
      i++;
      j++;
    } else if (j < m && (i >= n || lcs[i][j + 1] >= lcs[i + 1][j])) added.push(b[j++]);
    else removed.push(a[i++]);
  }
  flush();
  parts.forEach((part, index) => {
    if (index) root.append(' ');
    root.append(part);
  });
  return root;
}

/** A post's saved revisions, newest first, in a dialog. */
export async function postHistory(projectId: string, note: Note) {
  const modal = dialog('Note history'),
    rows = el('div');
  modal.append(rows);
  const load = async (before = 0) => {
    const page = await api<{
      entries: {entity_version: number; created_at: string; value: Note}[];
      next_before: number | null;
    }>(`/projects/${projectId}/editorial/${note.annotation_id}/history?before=${before}`);
    if (!modal.isConnected) return;
    for (const item of page.entries) {
      const row = el('section', 'thread-card'),
        state = noteState(item.value);
      row.append(
        el(
          'small',
          'muted',
          `Revision ${item.entity_version} · ${stateNames[state] ?? state} · ${cap(withWhom(item.value))}`
        ),
        el('p', 'thread-prose', item.value.body)
      );
      if (item.value.closure_reason) row.append(el('p', 'muted', item.value.closure_reason));
      rows.append(row);
    }
    if (page.next_before !== null) {
      const more = button(
        'Earlier revisions',
        async () => {
          await load(page.next_before!);
          more.remove();
        },
        'quiet'
      );
      rows.append(more);
    }
  };
  await load();
}
/** Closing without resolving asks why; the dialog stays until the close is saved. */
export function closeReasonDialog(close: (reason: string) => Promise<boolean>) {
  const modal = dialog('Close without resolving'),
    reason = el('textarea', 'thread-input');
  reason.rows = 3;
  reason.setAttribute('aria-label', 'Reason for closing');
  modal.append(
    reason,
    button(
      'Close note',
      async () => {
        if (!reason.value.trim()) {
          reason.focus();
          return;
        }
        if (await close(reason.value)) modal.close();
      },
      'primary'
    )
  );
  reason.focus();
}

/** Words a thread is about, in the passage's Tibetan or its translation, in Unicode scalar offsets. */
export interface AnchorSpan {
  side: 'source' | 'target';
  start: number;
  end: number;
  text: string;
}
export interface Anchor {
  en?: string;
  bo?: string;
  whole?: boolean;
  label?: string;
  from?: string;
}
export interface Message {
  key: string;
  who: Who /** Another person's username, or Former collaborator. */;
  name?: string;
  what?: string;
  meta?: string[];
  time?: string;
  body: () => Node[];
  replyTo?: Note;
}
export interface Place {
  label: string;
  title?: string;
  open: () => void | Promise<void>;
}
export interface Thread {
  key: string;
  open: boolean;
  created: string;
  order: number;
  anchor: Anchor;
  state: {text: string; tone?: 'you' | 'working'};
  turn: 'you' | 'translator' | 'open' | null;
  messages: Message[];
  signature: string;
  note?: ThreadNote;
  writing?: string;
  /** The words it is about, marked in the passage while the thread is pointed at or focused. */
  spans?: AnchorSpan[];
  /** Where it lives, in a list that holds more than one passage. */
  places?: Place[];
  /** A passage point (passage_points.py): answered from the foot. */
  point?: PointHandle;
  /** A voice note is in it: it stays with people, since the translator can't listen (voice_notes.py). */
  voice?: boolean;
}

/** A passage point's answers, in its thread's foot: keep the wording (what is written is the reason), ask the
 * translator, or reply. While a note about it is open, the foot is that note's, with Keep the wording for Resolve. */
export interface PointHandle {
  id: string;
  segmentId: number;
  /** Kept, by you, an agent or Ready: the foot offers Reopen. */
  kept: boolean;
  /** The words it is about, which a note about it is anchored to. */
  anchor: NoteAnchor | null;
  /** What the translator is asked when nothing is written. */
  question: () => string;
  keep: (reason: string) => Promise<boolean>;
  reopen: () => Promise<boolean>;
  /** A note about the point was posted. */
  posted: () => Promise<void>;
}

/** What a thread view needs from the list that shows it. */
export interface ThreadOwner {
  readonly host: {
    projectId: string;
    editionId: string;
    libraryId: string;
    prepare?: () => Promise<void>;
    notes?: NoteTools;
  };
  readonly sourceAnchor?: SourceNoteAnchor;
  readonly seenAt: string;
  readonly openedAt: string;
  findNote(rootId: string, id: string): Note | undefined;
  refreshNotes(): Promise<void>;
  changeNote(note: Note, patch: Record<string, unknown>, expectedRevision?: number): Promise<boolean>;
  retryNote(note: Note): Promise<void>;
  pauseTask(job: string): Promise<void>;
  hasMoreComments(id: string): boolean;
  loadMoreComments(id: string): Promise<void>;
  /** Marks a thread's words in the passage, or clears the mark. */
  highlight?(spans: AnchorSpan[] | null): void;
}

export function anchorNode(anchor: Anchor, open: boolean) {
  const node = el('span', 'conv-anchor');
  if (anchor.label) {
    node.append(el('span', 'conv-anchor-label', anchor.label));
    return node;
  }
  if (anchor.whole || (!anchor.en && !anchor.bo)) {
    node.append(el('span', 'conv-whole', 'On the whole passage'));
    return node;
  }
  if (!open && anchor.from !== undefined && anchor.en !== undefined) {
    node.append(el('del', '', anchor.from), ' ', anchor.en);
    return node;
  }
  if (anchor.en) {
    const words = el('span', '', anchor.en);
    words.dataset.noteField = 'anchor_text';
    node.append('“', words, '”');
  }
  if (anchor.bo) {
    const bo = el('span', 'conv-bo', anchor.bo);
    bo.lang = 'bo';
    if (!anchor.en) bo.dataset.noteField = 'anchor_text';
    node.append(bo);
  }
  return node;
}

/** A thread on screen. Its reply field and actions survive the updates that rewrite its messages. */
export class ThreadView {
  readonly root = el('article', 'conv-thread');
  private head = el('div', 'conv-thread-head');
  private body = el('div', 'conv-thread-body');
  private messages = el('div', 'conv-messages');
  private foot = el('div', 'conv-thread-foot');
  private editBox = el('div', 'conv-edit-box');
  private replyBox = el('div', 'conv-reply-box');
  private actionsBox = el('div', 'conv-thread-actions');
  private replying = el('p', 'conv-replying');
  private signature = '';
  private expanded = false;
  private unfolded = false;
  private more = false;
  private busy = false;
  private deferred = false;
  private composer: ThreadComposer | null = null;
  private composerFor = '';
  private replyParent: string | null = null;
  private editing: ThreadComposer | null = null;
  private shown = new Set<string>();
  private nodes = new Map<string, HTMLElement>();
  thread: Thread;
  constructor(
    private owner: ThreadOwner,
    thread: Thread
  ) {
    this.thread = thread;
    this.root.dataset.thread = thread.key;
    this.foot.append(this.editBox, this.replyBox, this.actionsBox);
    this.body.append(this.messages, this.foot);
    this.root.append(this.head, this.body);
    this.messages.addEventListener('focusout', () =>
      queueMicrotask(() => {
        if (this.deferred && !this.busy && !this.messages.contains(document.activeElement)) {
          this.deferred = false;
          this.update(this.thread, true);
        }
      })
    );
    // Pointing at a thread, or working in it, marks the words it is about in the passage.
    const mark = () => {
      if (this.thread.spans?.length) this.owner.highlight?.(this.thread.spans);
    };
    const unmark = () => {
      if (!this.root.matches(':hover') && !this.root.contains(document.activeElement))
        this.owner.highlight?.(null);
    };
    this.root.addEventListener('mouseenter', mark);
    this.root.addEventListener('focusin', mark);
    this.root.addEventListener('mouseleave', unmark);
    this.root.addEventListener('focusout', () => queueMicrotask(unmark));
    this.update(thread, true);
  }
  update(thread: Thread, force = false) {
    const signature =
      thread.signature + (this.expanded ? ':x' : '') + (this.unfolded ? ':u' : '') + (this.more ? ':m' : '');
    if (!force && signature === this.signature) {
      this.thread = thread;
      return;
    }
    // A decision in progress, or focus on a message's control, keeps the messages still until the next update.
    if (
      !force &&
      (this.busy || (this.messages.contains(document.activeElement) && thread.open === this.thread.open))
    ) {
      this.thread = thread;
      this.deferred = true;
      return;
    }
    this.deferred = false;
    this.thread = thread;
    this.signature = signature;
    this.root.dataset.state = thread.open ? 'open' : 'done';
    this.root.dataset.turn = thread.turn ?? '';
    if (thread.note) {
      this.root.dataset.status = noteState(thread.note);
      this.root.dataset.assigned = thread.note.assigned_to ?? 'reviewer';
    } else {
      delete this.root.dataset.status;
      delete this.root.dataset.assigned;
    }
    this.root.toggleAttribute('data-point', !!thread.point);
    const anchor = anchorNode(thread.anchor, thread.open),
      state = el('span', 'conv-state', thread.state.text);
    if (thread.state.tone) state.dataset.tone = thread.state.tone;
    const places = (thread.places ?? []).map(place => {
      const link = button(place.label, () => place.open(), 'conv-link conv-place');
      if (place.title) link.title = place.title;
      return link;
    });
    if (thread.open) {
      this.head.replaceChildren(anchor, ...places, state);
      this.body.hidden = false;
    } else {
      const line = button(
        '',
        () => {
          this.expanded = !this.expanded;
          this.update(this.thread, true);
        },
        'conv-thread-line'
      );
      line.setAttribute('aria-expanded', String(this.expanded));
      line.append(anchor, state);
      this.head.replaceChildren(line, ...places);
      this.body.hidden = !this.expanded;
      if (!this.expanded) {
        this.dropComposer();
        this.replyBox.replaceChildren();
        return;
      }
    }
    this.renderMessages(thread);
    this.renderFoot(thread);
  }
  private renderMessages(thread: Thread) {
    const all = thread.messages,
      keep = new Set<number>([0]),
      seenAt = this.owner.seenAt,
      openedAt = this.owner.openedAt;
    const unseen = (message: Message) =>
      !!seenAt &&
      message.who !== 'you' &&
      !!message.time &&
      message.time > seenAt &&
      message.time <= openedAt;
    for (let index = Math.max(0, all.length - 4); index < all.length; index++) keep.add(index);
    all.forEach((message, index) => {
      if (unseen(message)) keep.add(index);
    });
    const unfold = all.length <= 6 || this.unfolded;
    const nodes: Node[] = [],
      used = new Map<string, HTMLElement>();
    let folded = 0,
      marked = false;
    const flush = () => {
      if (!folded) return;
      nodes.push(
        button(
          cap(counted(folded, 'earlier message', 'earlier messages')),
          () => {
            this.unfolded = true;
            this.update(this.thread, true);
          },
          'conv-fold'
        )
      );
      folded = 0;
    };
    all.forEach((message, index) => {
      if (!unfold && !keep.has(index)) {
        folded++;
        return;
      }
      flush();
      if (!marked && unseen(message)) {
        nodes.push(el('p', 'conv-new', 'New since you last looked'));
        marked = true;
      }
      // A message that has not changed keeps its node, so a selection in it, or its place, survives the update.
      let node = this.nodes.get(message.key);
      if (!node) {
        node = this.messageNode(message);
        if (!this.shown.has(message.key) && message.time && message.time > openedAt)
          node.classList.add('conv-arrived');
      }
      this.shown.add(message.key);
      used.set(message.key, node);
      nodes.push(node);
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
    while (previous ? previous.nextSibling : this.messages.firstChild)
      (previous ? previous.nextSibling! : this.messages.firstChild!).remove();
  }
  private messageNode(message: Message) {
    const node = el('div', 'conv-message'),
      head = el('p', 'conv-message-head');
    node.dataset.who = message.who;
    node.dataset.message = message.key;
    head.append(el('span', 'conv-who', message.name ?? names[message.who]));
    if (agents.has(message.who)) head.append(el('span', 'conv-ai', 'ai'));
    const parts = [
      message.what ? el('span', 'conv-what', message.what) : null,
      ...(message.meta ?? []).map(meta => el('span', 'conv-meta', meta))
    ].filter(Boolean) as HTMLElement[];
    parts.forEach((part, index) => {
      head.append(index ? el('span', 'conv-sep', '·') : ' ', part);
    });
    // Answering one message in particular: its Reply sits on the message's own line, beside the time, until you need it.
    const note = message.replyTo,
      time = message.time ? timestamp(message.time, 'conv-time') : null;
    if (note && this.thread.open && this.thread.note) {
      const reply = button('Reply', () => this.replyTo(note), 'conv-reply');
      reply.setAttribute('aria-label', `Reply to ${noteName(note)}`);
      head.append(reply);
    }
    if (time) head.append(time);
    node.append(head, ...message.body());
    return node;
  }
  private dropComposer() {
    this.composer?.root.remove();
    this.composer = null;
    this.composerFor = '';
  }
  private replyTo(note: Note) {
    if (!this.thread.note) return;
    this.replyParent = note.annotation_id;
    this.update(this.thread, true);
    this.composer?.focus();
  }
  /** One control in the foot: it holds the thread still while it works, then draws the thread again. */
  private act(actions: HTMLElement, label: string, run: () => Promise<unknown>, className = 'conv-link') {
    const control = button(
      label,
      async () => {
        if (this.busy) return;
        this.busy = true;
        actions.querySelectorAll('button').forEach(b => (b.disabled = true));
        try {
          await run();
        } finally {
          this.busy = false;
          this.update(this.thread, true);
        }
      },
      className
    );
    control.disabled = this.busy;
    return control;
  }
  private focusedAction() {
    return this.actionsBox.contains(document.activeElement)
      ? (document.activeElement?.getAttribute('aria-label') ?? document.activeElement?.textContent)
      : null;
  }
  private refocus(focused: string | null | undefined) {
    if (focused)
      [...this.actionsBox.querySelectorAll<HTMLElement>('button')]
        .find(b => (b.getAttribute('aria-label') ?? b.textContent) === focused)
        ?.focus({preventScroll: true});
  }
  private placeReply(reply: Node[]) {
    if (
      reply.length !== this.replyBox.childNodes.length ||
      reply.some((node, index) => this.replyBox.childNodes[index] !== node)
    )
      this.replyBox.replaceChildren(...reply);
  }
  /** Keeping the wording takes what is written as the reason, and the field empties once it is kept. */
  private async keep(point: PointHandle) {
    const composer = this.composer,
      reason = composer?.written ?? '';
    if (await point.keep(reason)) composer?.clear();
  }
  /** A point nobody has written about yet: one field, and the three answers. */
  private renderPoint(thread: Thread, point: PointHandle) {
    const focused = this.focusedAction();
    if (this.editBox.firstChild) {
      this.editing = null;
      this.editBox.replaceChildren();
    }
    if (thread.open) {
      const key = `point:${point.id}`;
      if (!this.composer || this.composerFor !== key) {
        this.dropComposer();
        this.composerFor = key;
        this.composer = new ThreadComposer({
          projectId: this.owner.host.projectId,
          editionId: this.owner.host.editionId,
          libraryId: this.owner.host.libraryId,
          segmentId: point.segmentId,
          prepare: this.owner.host.prepare,
          posted: () => point.posted(),
          point: {id: point.id, anchor: point.anchor, question: point.question},
          placeholder: 'Reply, or why you keep it…'
        });
      }
      this.placeReply([this.composer.root]);
    } else {
      this.dropComposer();
      this.placeReply([]);
    }
    const actions = el('div', 'conv-actions');
    if (thread.open)
      actions.append(
        declines(this.act(actions, 'Keep the wording', () => this.keep(point))),
        this.act(actions, 'Ask the translator', () => this.composer!.submitTo('translator')),
        this.act(actions, 'Reply', () => this.composer!.submitTo('reviewer'))
      );
    else if (point.kept) actions.append(this.act(actions, 'Reopen', () => point.reopen()));
    this.actionsBox.replaceChildren(actions);
    this.refocus(focused);
  }
  private renderFoot(thread: Thread) {
    const note = thread.note,
      point = thread.point;
    this.foot.hidden = !note && !point;
    if (!note && !point) {
      this.dropComposer();
      this.editBox.replaceChildren();
      this.replyBox.replaceChildren();
      this.actionsBox.replaceChildren();
      return;
    }
    if (!note) {
      this.renderPoint(thread, point!);
      return;
    }
    const focused = this.focusedAction();
    // The edit and reply fields keep their place, so an update never takes the caret from someone writing.
    if (!this.editing && this.editBox.firstChild) this.editBox.replaceChildren();
    const reply: Node[] = [];
    if (thread.open && !this.editing) {
      const parent = (this.replyParent && this.owner.findNote(note.annotation_id, this.replyParent)) || note;
      if (!this.composer || this.composerFor !== parent.annotation_id) {
        this.dropComposer();
        this.composerFor = parent.annotation_id;
        this.composer = new ThreadComposer(
          {
            projectId: this.owner.host.projectId,
            editionId: note.translation_edition_id ?? this.owner.host.editionId,
            libraryId: this.owner.host.libraryId,
            segmentId: note.segment_id,
            prepare: this.owner.host.prepare,
            sourceAnchor: this.owner.sourceAnchor,
            placeholder: point ? 'Reply, or why you keep it…' : undefined,
            voice: true,
            posted: async () => {
              if (this.replyParent) {
                this.replyParent = null;
                this.update(this.thread, true);
              }
              await this.owner.refreshNotes();
            }
          },
          parent
        );
      }
      // A voice reply while the thread is with people; Golden Edition commentary stays written.
      this.composer.setVoice(
        !this.owner.sourceAnchor &&
          !note.tags?.includes('golden-edition') &&
          note.assigned_to !== 'translator'
      );
      if (parent !== note) {
        this.replying.replaceChildren(
          `Replying to ${noteName(parent)} `,
          button(
            'Cancel',
            () => {
              this.replyParent = null;
              this.update(this.thread, true);
              this.composer?.focus();
            },
            'conv-link'
          )
        );
        reply.push(this.replying);
      }
      reply.push(this.composer.root);
    } else if (!thread.open) {
      this.replyParent = null;
      this.dropComposer();
    }
    this.placeReply(reply);
    const actions = el('div', 'conv-actions'),
      assigned = note.assigned_to ?? 'reviewer',
      task = note.task,
      rows: Node[] = [];
    const act = (label: string, run: () => Promise<unknown>, className = 'conv-link') =>
      this.act(actions, label, run, className);
    const tools = this.owner.host.notes,
      golden = !!this.owner.sourceAnchor || !!note.tags?.includes('golden-edition');
    if (thread.open) {
      if (!golden && !(thread.voice && assigned !== 'translator')) {
        const ask = act(
          'Ask the translator',
          () =>
            this.owner.changeNote(note, {assigned_to: assigned === 'translator' ? 'reviewer' : 'translator'}),
          'conv-toggle'
        );
        ask.setAttribute('aria-pressed', String(assigned === 'translator'));
        actions.append(ask);
      }
      // A note about a point ends with the point: keeping the wording resolves it.
      actions.append(
        point
          ? declines(act('Keep the wording', () => this.keep(point)))
          : act('Resolve', () => this.owner.changeNote(note, {state: 'completed'}))
      );
      if (!golden) {
        if (task && ['queued', 'running'].includes(task.state))
          actions.append(act('Pause the translator', () => this.owner.pauseTask(task.id)));
        else if (
          task &&
          assigned === 'translator' &&
          ['paused', 'failed', 'blocked', 'cancelled'].includes(task.state)
        )
          actions.append(act('Try again', () => this.owner.retryNote(note)));
      }
    } else actions.append(act('Reopen', () => this.owner.changeNote(note, {state: 'open'})));
    // The rarer actions wait behind one control, in the same place on every thread.
    const toggle = button(
      '⋯',
      () => {
        this.more = !this.more;
        this.update(this.thread, true);
      },
      'conv-link conv-more'
    );
    toggle.setAttribute('aria-label', 'More');
    toggle.setAttribute('aria-expanded', String(this.more));
    actions.append(toggle);
    if (this.owner.hasMoreComments(note.annotation_id))
      actions.append(act('Load more replies', () => this.owner.loadMoreComments(note.annotation_id)));
    if (task?.error && thread.open && assigned === 'translator')
      rows.push(el('p', 'conv-error', task.error.message));
    rows.push(actions);
    if (this.more) {
      const extra = el('div', 'conv-actions conv-extra');
      extra.append(
        button(this.editing ? 'Stop editing' : 'Edit note', () => this.edit(note), 'conv-link'),
        button('Note history', () => postHistory(this.owner.host.projectId, note), 'conv-link')
      );
      if (tools && !this.owner.sourceAnchor && note.segment_id !== null) {
        extra.append(button('Reattach to the selected text', () => tools.reattach(note), 'conv-link'));
        note.variants.forEach((variant, index) =>
          extra.append(
            button(
              `Apply ${variant.witness || 'variant'} reading`,
              () => tools.variant(note, index),
              'conv-link'
            )
          )
        );
      }
      if (thread.open)
        extra.append(
          button(
            'Close without resolving…',
            () =>
              closeReasonDialog(async reason => {
                return this.owner.changeNote(note, {state: 'closed', reason}, note.entity_version);
              }),
            'conv-link'
          )
        );
      if (thread.open && !golden && assigned !== 'unassigned')
        extra.append(act('Unassign', () => this.owner.changeNote(note, {assigned_to: 'unassigned'})));
      rows.push(extra);
    }
    this.actionsBox.replaceChildren(...rows);
    this.refocus(focused);
  }
  /** One editor: the note's words, here; its kind, references and apparatus behind Details. */
  private edit(note: ThreadNote) {
    if (this.editing) {
      this.editing = null;
      this.editBox.replaceChildren();
      this.update(this.thread, true);
      return;
    }
    const editor = new ThreadComposer(
      {
        projectId: this.owner.host.projectId,
        editionId: note.translation_edition_id ?? this.owner.host.editionId,
        libraryId: this.owner.host.libraryId,
        segmentId: note.segment_id,
        prepare: this.owner.host.prepare,
        sourceAnchor: this.owner.sourceAnchor,
        posted: () => this.owner.refreshNotes()
      },
      undefined,
      note
    );
    editor.root.addEventListener('thread:edited', () => {
      this.editing = null;
      this.editBox.replaceChildren();
      void this.owner.refreshNotes();
      this.update(this.thread, true);
    });
    const tools = this.owner.host.notes,
      rail = el('div', 'conv-actions conv-edit-more');
    if (tools && !this.owner.sourceAnchor)
      rail.append(button('Edit note details', () => tools.edit(note), 'conv-link'));
    rail.append(button('Cancel', () => this.edit(note), 'conv-link'));
    this.editing = editor;
    this.more = false;
    this.editBox.replaceChildren(editor.root, rail);
    this.update(this.thread, true);
    editor.focus();
  }
  /** One of the thread's fields, for search to mark: its anchor or a message's text. The thread unfolds to show it. */
  field(id: string, name: string) {
    if (!this.thread.open && !this.expanded) this.expanded = true;
    this.unfolded = true;
    this.update(this.thread, true);
    if (name === 'anchor_text')
      return this.head.querySelector<HTMLElement>('[data-note-field="anchor_text"]');
    const message = [...this.messages.querySelectorAll<HTMLElement>('.conv-message')].find(node =>
      node.dataset.message?.startsWith(`note:${id}:`)
    );
    return message?.querySelector<HTMLElement>(`[data-note-field="${name}"]`) ?? null;
  }
  focusComposer() {
    this.composer?.focus();
  }
  dispose() {
    this.dropComposer();
    this.editing?.root.remove();
    this.root.remove();
  }
}

export interface NoteThreadOptions {
  comments: ThreadNote[];
  /** More replies wait to be loaded. */
  more?: boolean;
  /** Ready was marked after this note arrived, so it was acknowledged then. */
  acknowledged?: boolean;
  sourceAnchor?: SourceNoteAnchor;
  places?: Place[];
}

/** A note and its replies as a thread: who wrote each message, whose turn it is, and what the translator changed. */
export function noteThread(note: ThreadNote, options: NoteThreadOptions): Thread {
  const comments = options.comments,
    status = noteState(note),
    who = noteWho(note);
  const assigned = note.assigned_to ?? 'reviewer',
    task = note.task,
    last = comments.at(-1) ?? note;
  const writing =
    status === 'open' && assigned === 'translator' && !!task && ['queued', 'running'].includes(task.state);
  let state: Thread['state'], turn: Thread['turn'];
  if (status === 'closed') {
    state = {text: 'Closed'};
    turn = null;
  } else if (status === 'completed') {
    state = {text: 'Resolved'};
    turn = null;
  } else if (options.acknowledged) {
    state = {text: ACKNOWLEDGED};
    turn = null;
  } else if (writing) {
    state = {text: 'Translator writing…', tone: 'working'};
    turn = 'translator';
  } else if (
    assigned === 'translator' &&
    task &&
    ['paused', 'blocked', 'failed', 'cancelled'].includes(task.state)
  ) {
    state = {text: task.state === 'paused' ? 'Translator paused' : 'Translator stopped', tone: 'you'};
    turn = 'you';
  } else if (assigned === 'translator') {
    state =
      noteWho(last) === 'translator'
        ? {text: 'Your turn', tone: 'you'}
        : {text: 'Waiting for the translator'};
    turn = noteWho(last) === 'translator' ? 'you' : 'translator';
  } else if (noteWho(last) !== 'you') {
    state = {text: 'Your turn', tone: 'you'};
    turn = 'you';
  } else {
    state = {text: 'Open'};
    turn = 'open';
  }
  let body = note.body,
    anchor: Anchor = note.anchor_text
      ? note.anchor_side === 'source'
        ? {bo: note.anchor_text}
        : {en: note.anchor_text}
      : options.sourceAnchor
        ? {label: 'Insertion point'}
        : note.segment_id === null
          ? {label: 'Project-wide'}
          : {whole: true};
  const quoted = who === 'editor' ? /^“([^”]+)”\n\n([\s\S]+)$/.exec(note.body) : null;
  if (quoted) {
    anchor = {en: quoted[1]};
    body = quoted[2];
  }
  const spans: AnchorSpan[] =
    !quoted &&
    note.anchor_text &&
    note.start !== null &&
    note.end !== null &&
    note.anchor_status !== 'unresolved' &&
    !options.sourceAnchor
      ? [{side: note.anchor_side, start: note.start, end: note.end, text: note.anchor_text}]
      : [];
  const rootMessage: Message = {
    key: `note:${note.annotation_id}:${note.entity_version}:${hash(JSON.stringify([note.body, note.body_marks, note.state, note.closure_reason, note.assigned_to, note.anchor_status]))}`,
    who,
    time: note.created_at ?? note.updated_at,
    name: who === 'person' ? personName(note.author_username) : undefined,
    what: who === 'editor' ? 'asks before the final pass' : undefined,
    meta: [
      ...(note.type !== 'editorial' ? [noteTypes[note.type]] : []),
      ...((who === 'you' || who === 'person') && assigned === 'translator' ? ['to the translator'] : []),
      ...(note.anchor_status === 'unresolved' ? ['on an earlier wording'] : [])
    ],
    body: () => {
      const nodes: Node[] = [renderNoteBody({...note, body}, 'conv-body')];
      if (note.raw_apparatus) {
        const raw = el('p', 'conv-body conv-bo', note.raw_apparatus);
        raw.lang = 'bo';
        raw.dataset.noteField = 'raw_apparatus';
        nodes.push(raw);
      }
      if (note.reference) {
        const reference = el('details', 'conv-details');
        reference.append(
          el('summary', '', 'Reference · ' + (note.reference.title || 'Earlier text')),
          el('p', 'conv-aside', [note.reference.author, note.reference.locator].filter(Boolean).join(' · ')),
          el('blockquote', 'conv-body', note.reference.passage)
        );
        nodes.push(reference);
      }
      if (note.variants?.length) {
        const variants = el('details', 'conv-details');
        variants.append(el('summary', '', 'Variant readings'));
        for (const variant of note.variants) {
          const reading = el('p', 'conv-body conv-bo', variant.reading);
          reading.lang = 'bo';
          variants.append(el('small', 'conv-aside', variant.witness + ' · ' + variant.locator), reading);
        }
        nodes.push(variants);
      }
      if (status === 'closed' && note.closure_reason)
        nodes.push(el('p', 'conv-aside', `Closed: ${note.closure_reason}`));
      return nodes;
    }
  };
  const messages = [
    rootMessage,
    ...comments.map((comment): Message => {
      const by = noteWho(comment),
        result = comment.translator_result;
      const parent =
        comment.parent_annotation_id && comment.parent_annotation_id !== note.annotation_id
          ? comments.find(c => c.annotation_id === comment.parent_annotation_id)
          : undefined;
      return {
        key: `note:${comment.annotation_id}:${comment.entity_version}`,
        who: by,
        time: comment.created_at ?? comment.updated_at,
        replyTo: comment,
        name: by === 'person' ? personName(comment.author_username) : undefined,
        what: result
          ? result.applied
            ? 'revised the working draft'
            : result.stale
              ? 'replied, without changing the draft'
              : 'replied'
          : undefined,
        meta: parent ? [`to ${noteName(parent)}`] : [],
        body: () => {
          const nodes: Node[] = [renderNoteBody(comment, 'conv-body')];
          if (
            result &&
            (result.applied ||
              (result.proposed_after !== undefined && result.proposed_after !== result.captured_before))
          ) {
            const change = el('div', 'conv-body conv-revision');
            change.append(
              wordingChange(result.captured_before ?? result.before, result.proposed_after ?? result.after)
            );
            nodes.push(
              change,
              el(
                'p',
                'conv-aside',
                result.applied
                  ? 'Saved as a working draft, not yet accepted.'
                  : 'Not applied: the passage changed first.'
              )
            );
          }
          return nodes;
        }
      };
    })
  ];
  return {
    key: `note:${note.annotation_id}`,
    open: status === 'open',
    created: note.created_at ?? note.updated_at,
    order: 0,
    anchor,
    state,
    turn,
    note,
    messages,
    spans,
    places: options.places,
    voice: !!note.voice || comments.some(comment => !!comment.voice),
    writing: writing ? 'The translator is writing…' : undefined,
    signature: JSON.stringify([
      note,
      messages.map(message => message.key),
      options.more,
      options.acknowledged,
      state,
      options.places?.map(place => place.label)
    ])
  };
}
