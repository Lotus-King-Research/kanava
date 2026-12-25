import {accountDatabase} from './account';
import {
  actionBar,
  api,
  ApiError,
  apart,
  button,
  clientId,
  dialog,
  dialogActions,
  el,
  field,
  input,
  notify,
  operation,
  report
} from './client';
import {drawIcon} from './navigation_icons';
import {moveCuts} from './split_places';
import {capture, insertPlainText, readText, restoreSelection, type TextSelection} from './text';
import {TextViewport, type ViewUnit} from './viewport';
import type {Edition, Row, Segment} from './types';

const passages = (n: number) => `${n} ${n === 1 ? 'passage' : 'passages'}`;
/** What Finish kept and what it left for translation, in every new edition. ``translate`` counts every passage that
 * could not keep its English, changed or not, so it is never called "changed"; editions are summed, never picked. */
export function carryNotice(carry: {carried: number; translate: number}[]) {
  const kept = carry.reduce((n, item) => n + item.carried, 0),
    again = carry.reduce((n, item) => n + item.translate, 0);
  return carry.length === 1
    ? `Kept the English of ${passages(kept)}; ${passages(again)} left for translation.`
    : `Kept the English of ${passages(kept)} across ${carry.length} editions; ${passages(again)} left for translation.`;
}

export interface SourcePassage {
  segment_id: number;
  text: string;
  split_offsets: number[];
}
export interface SourceDraftState {
  source_draft_id: string;
  project_id: string;
  parent_source_edition_id: string;
  working_source_edition_id: string | null;
  base_text_version_id: string;
  name: string;
  reason: string;
  passages: SourcePassage[];
  join_after: number[];
  entity_version: number;
  state: 'editing' | 'completed' | 'abandoned';
}
interface Content {
  name: string;
  reason: string;
  passages: SourcePassage[];
  join_after: number[];
}
interface Journal {
  key: string;
  token: string;
  base: number;
  content: Content;
}
interface Change {
  before: Content;
  after: Content;
  id: number | null;
  selection: TextSelection | null;
  at: number;
  kind: string;
}
interface Mounted {
  node: HTMLElement;
  row: HTMLElement;
  original: string;
  controls: HTMLElement;
  was: HTMLElement;
}
const database = new Promise<IDBDatabase>((resolve, reject) => {
  const request = indexedDB.open(accountDatabase('kanava-source-drafts'), 1);
  request.onupgradeneeded = () => request.result.createObjectStore('pending', {keyPath: 'key'});
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});
async function journal(key: string, value?: Journal | null, token?: string): Promise<Journal | null> {
  const db = await database;
  return new Promise((resolve, reject) => {
    const tx = db.transaction('pending', value === undefined ? 'readonly' : 'readwrite');
    const store = tx.objectStore('pending');
    const request = store.get(key);
    let result: Journal | null = null;
    request.onsuccess = () => {
      result = request.result ?? null;
      if (value) store.put(value);
      else if (value === null && (!token || result?.token === token)) store.delete(key);
    };
    tx.oncomplete = () => resolve(result);
    tx.onerror = () => reject(tx.error);
  });
}
/** The journal under `to`, taking up the one under `from` when `to` has none: a copy kept before each window had its own (#120). */
async function adopt(from: string, to: string): Promise<Journal | null> {
  const db = await database;
  return new Promise((resolve, reject) => {
    const tx = db.transaction('pending', 'readwrite');
    const store = tx.objectStore('pending');
    let result: Journal | null = null;
    const own = store.get(to);
    own.onsuccess = () => {
      result = own.result ?? null;
      if (result) return;
      const old = store.get(from);
      old.onsuccess = () => {
        if (!old.result) return;
        result = {...old.result, key: to};
        store.put(result);
        store.delete(from);
      };
    };
    tx.oncomplete = () => resolve(result);
    tx.onerror = () => reject(tx.error);
  });
}
/** Where a passage splits: at the caret, or after what is selected. A selection with no text after it, up to the end or
 * the next split, becomes the new passage itself. Null where either side would hold no text. */
function splitPoint(text: string, splits: number[], {start, end}: TextSelection) {
  const chars = Array.from(text),
    cuts = [0, ...splits, chars.length];
  const holdsText = (from: number, to: number) => !!chars.slice(from, to).join('').trim();
  return (
    [end, start].find(
      at =>
        !cuts.includes(at) &&
        holdsText(Math.max(0, ...cuts.filter(cut => cut < at)), at) &&
        holdsText(at, Math.min(chars.length, ...cuts.filter(cut => cut > at)))
    ) ?? null
  );
}
const same = (a: Content, b: Content) => JSON.stringify(a) === JSON.stringify(b);

export class SourceEditor {
  private content: Content;
  private mounted = new Map<number, Mounted>();
  private originals = new Map<number, string>();
  private composing = new Set<number>();
  private compositionDone: (() => void)[] = [];
  private viewport: TextViewport | null = null;
  private toolbar = el('div', 'source-edit-bar');
  private host = el('div', 'source-edit-host');
  private status = el('span', 'source-edit-status');
  private recovery = button('Review local recovery', () => this.recover(), 'recovery');
  /** Shown only once a save to the library has failed; a draft that is saving or saved has nothing to retry. */
  private retry = button('Retry source save', () => this.flush(), 'quiet');
  private timer = 0;
  private flight: Promise<void> | null = null;
  private generation = 0;
  private token = '';
  private dirty = false;
  private conflicted = false;
  private alive = true;
  private history: Change[] = [];
  private redoStack: Change[] = [];
  private undoButton: HTMLButtonElement | null = null;
  private redoButton: HTMLButtonElement | null = null;
  private finishButton: HTMLButtonElement | null = null;
  private discardButton: HTMLButtonElement | null = null;
  private pendingBefore = new Map<
    number,
    {content: Content; selection: TextSelection | null; kind: string}
  >();
  private stored: Journal | null = null;
  constructor(
    private scroll: HTMLElement,
    public draft: SourceDraftState,
    private edition: Edition,
    private libraryId: string,
    private close: () => Promise<void>,
    private saved: () => void
  ) {
    this.content = this.fromDraft(draft);
  }
  get id() {
    return this.draft.source_draft_id;
  }
  /** Where the draft stands (saving, saved, not saved, changed elsewhere): the place shows it in its header's save line. */
  get statusNode() {
    return this.status;
  }
  get pending() {
    return this.dirty || this.composing.size > 0;
  }
  private get path() {
    return '/source-drafts/' + this.id;
  }
  /** Each window keeps its own copy, so two windows editing one draft never overwrite each other's recovery. */
  private get key() {
    return this.libraryId + ':' + clientId + ':' + this.id;
  }
  private fromDraft(draft: SourceDraftState): Content {
    return structuredClone({
      name: draft.name,
      reason: draft.reason,
      passages: draft.passages,
      join_after: draft.join_after
    });
  }
  private snapshot() {
    return structuredClone(this.content);
  }
  private passage(id: number) {
    return this.content.passages.find(p => p.segment_id === id);
  }
  async mount(passage?: number) {
    this.scroll.replaceChildren(this.toolbar, this.host);
    this.scroll.classList.remove('reader-view');
    this.scroll.classList.add('source-edit-workspace');
    this.host.classList.add('text-scroll');
    this.status.role = 'status';
    this.status.textContent = 'Draft · nothing changes until you finish';
    this.recovery.hidden = true;
    this.retry.hidden = true;
    // One bar says where you are and holds every action: Discard apart at the left, Undo and Redo, then Finish, which
    // asks for whatever it needs. Each waits for something to act on. Where the draft stands is the place's save line.
    const finish = (this.finishButton = button('Finish…', () => this.preview(), 'primary'));
    finish.setAttribute('aria-label', 'Finish');
    this.discardButton = button('Discard changes', () => this.confirmAbandon(), 'quiet');
    this.undoButton = button('Undo', () => this.undo(), 'quiet');
    this.redoButton = button('Redo', () => this.undo(true), 'quiet');
    const commands = actionBar(
      apart(this.discardButton),
      this.recovery,
      this.retry,
      this.undoButton,
      this.redoButton,
      finish
    );
    commands.classList.add('source-edit-commands');
    this.toolbar.append(
      el('p', 'muted', 'Correct the Tibetan here. Your translation stays as it is until you press Finish.'),
      commands
    );
    this.syncHistory();
    this.viewport = new TextViewport(
      this.host,
      {...this.edition, name: this.content.name},
      this.libraryId,
      async () => {},
      async () => {},
      {
        dataPath: this.path,
        label: 'The Tibetan, to correct',
        mount: (row, unit) => this.row(row, unit),
        update: row => row,
        retain: id =>
          this.composing.has(id) ||
          !!this.mounted.get(id)?.node.contains(document.activeElement) ||
          (this.dirty && !!this.passage(id)),
        release: id => this.mounted.delete(id)
      }
    );
    this.viewport.bare = true;
    await this.viewport.mount();
    // A long text can be gone through by number.
    if (this.viewport.total > 100) {
      const to = input('', 'number'),
        go = el('form', 'source-edit-go');
      to.min = '1';
      to.max = String(this.viewport.total);
      to.placeholder = 'Passage';
      to.setAttribute('aria-label', 'Go to passage');
      const press = button('Go', () => {}, 'quiet');
      press.type = 'submit';
      go.append(to, press);
      go.addEventListener('submit', event => {
        event.preventDefault();
        if (to.value) void this.viewport?.jump(Number(to.value)).catch(report);
      });
      this.discardButton.after(go);
    }
    if (passage && passage <= this.viewport.total) await this.viewport.jump(passage);
    this.stored = await adopt(this.libraryId + ':' + this.id, this.key);
    if (this.stored && !same(this.stored.content, this.content)) this.recovery.hidden = false;
  }
  private row(data: Row, _unit: ViewUnit) {
    const id = data.segment.segment_id;
    this.originals.set(id, data.segment.source_text);
    const row = el('article', 'segment-row source-edit-row');
    row.dataset.segment = String(id);
    row.dataset.format = data.formatting ?? 'body';
    row.dataset.kind = data.segment.type;
    const column = el('div', 'source-edit-column'),
      node = el('div', 'source-text tibetan source-edit-text editable');
    node.contentEditable = 'true';
    node.role = 'textbox';
    node.ariaMultiLine = 'true';
    node.lang = 'bo';
    node.dataset.side = 'source';
    node.dataset.readerPart = 'source';
    node.setAttribute('aria-label', `Tibetan passage ${id}`);
    const controls = el('div', 'source-boundary-controls'),
      was = el('p', 'source-was');
    column.append(node, was);
    row.append(el('span', 'source-edit-number', String(id).padStart(2, '0')), column, controls);
    this.mounted.set(id, {node, row, original: data.segment.source_text, controls, was});
    this.draw(id);
    node.addEventListener('compositionstart', () => {
      this.pendingBefore.set(id, {content: this.snapshot(), selection: capture(node), kind: 'composition'});
      this.composing.add(id);
      clearTimeout(this.timer);
    });
    node.addEventListener('compositionend', () => {
      this.composing.delete(id);
      this.changedText(id);
      if (!this.composing.size) this.compositionDone.splice(0).forEach(done => done());
    });
    node.addEventListener('beforeinput', event => {
      if (this.composing.has(id) || event.isComposing) return;
      if (['historyUndo', 'historyRedo'].includes(event.inputType)) {
        event.preventDefault();
        void this.undo(event.inputType === 'historyRedo').catch(report);
        return;
      }
      const at = this.partEdge(node, event.inputType);
      if (at !== null) {
        event.preventDefault();
        this.unsplit(id, at);
        return;
      }
      this.pendingBefore.set(id, {content: this.snapshot(), selection: capture(node), kind: event.inputType});
      if (event.inputType === 'insertParagraph') {
        event.preventDefault();
        document.execCommand('insertText', false, '\n');
      }
    });
    node.addEventListener('input', () => {
      if (!this.composing.has(id)) this.changedText(id);
    });
    node.addEventListener('paste', event => {
      if (this.composing.has(id)) return;
      event.preventDefault();
      this.pendingBefore.set(id, {content: this.snapshot(), selection: capture(node), kind: 'paste'});
      insertPlainText(node, event.clipboardData?.getData('text/plain') ?? '');
    });
    node.addEventListener('keydown', event => {
      if (this.composing.has(id) || event.isComposing) return;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'z') {
        event.preventDefault();
        event.stopPropagation();
        void this.undo(event.shiftKey).catch(report);
      }
    });
    node.addEventListener('blur', () => {
      if (!this.composing.has(id)) void this.flush().catch(report);
    });
    return row;
  }
  private setPassage(id: number, text: string, splits: number[]) {
    this.content.passages = this.content.passages.filter(p => p.segment_id !== id);
    if (text !== this.originals.get(id) || splits.length)
      this.content.passages.push({segment_id: id, text, split_offsets: splits});
    this.content.passages.sort((a, b) => a.segment_id - b.segment_id);
  }
  private changedText(id: number) {
    const item = this.mounted.get(id);
    if (!item) return;
    const before = this.pendingBefore.get(id) ?? {content: this.snapshot(), selection: null, kind: 'edit'};
    const text = readText(item.node),
      previous = this.passage(id),
      splits = previous?.split_offsets ?? [];
    if (splits.length) {
      // Each part is a line of its own. While the lines are as they were drawn, their lengths say where it divides.
      const parts = [...item.node.childNodes].filter(part => part.textContent),
        drawn =
          parts.length === splits.length + 1 &&
          parts.every(
            part => (part as Element).matches?.('.source-part') && !(part as Element).children.length
          );
      let total = 0;
      const places = drawn
          ? parts.slice(0, -1).map(part => (total += Array.from(part.textContent!).length))
          : moveCuts(previous!.text, text, splits),
        whole = [0, ...places, Array.from(text).length],
        kept = places.filter(
          (at, i) =>
            Array.from(text).slice(whole[i], at).join('').trim() &&
            Array.from(text)
              .slice(at, whole[i + 2])
              .join('')
              .trim()
        );
      this.setPassage(id, text, kept);
      if (!drawn || kept.length !== splits.length) {
        const selection = capture(item.node);
        this.draw(id);
        if (selection) restoreSelection(item.node, selection);
      }
    } else this.setPassage(id, text, []);
    this.pendingBefore.delete(id);
    this.record(before.content, id, before.selection, before.kind);
    this.boundaries(id);
  }
  /** Backspace at the start of a part, or Delete at the end of one, takes back the split there. */
  private partEdge(node: HTMLElement, kind: string): number | null {
    const back = kind === 'deleteContentBackward';
    const selection = getSelection();
    if ((!back && kind !== 'deleteContentForward') || !selection?.isCollapsed) return null;
    const anchor = selection.anchorNode,
      part = (anchor instanceof Element ? anchor : anchor?.parentElement)?.closest<HTMLElement>(
        '.source-part'
      );
    if (!part || !node.contains(part)) return null;
    const at = capture(node)!.start;
    let start = 0;
    for (const other of node.children) {
      const end = start + Array.from(other.textContent!).length;
      if (other === part)
        return back ? (at === start && start ? start : null) : at === end && part.nextSibling ? end : null;
      start = end;
    }
    return null;
  }
  private unsplit(id: number, at?: number) {
    const item = this.mounted.get(id),
      now = this.passage(id);
    if (!item || !now) return;
    const before = this.snapshot(),
      selection = capture(item.node);
    this.setPassage(id, now.text, at === undefined ? [] : now.split_offsets.filter(place => place !== at));
    this.record(before, id, selection, 'boundary');
    this.draw(id);
    if (selection) restoreSelection(item.node, selection);
  }
  /** A passage's text as it now stands: whole, or each part it was split into on a line of its own. */
  private draw(id: number) {
    const item = this.mounted.get(id);
    if (!item) return;
    const now = this.passage(id),
      text = now?.text ?? item.original,
      splits = now?.split_offsets ?? [];
    if (splits.length) {
      const chars = Array.from(text),
        cuts = [0, ...splits, chars.length];
      item.node.replaceChildren(
        ...cuts.slice(1).map((end, i) => el('span', 'source-part', chars.slice(cuts[i], end).join('')))
      );
    } else item.node.textContent = text;
    this.boundaries(id);
  }
  private record(before: Content, id: number | null, selection: TextSelection | null, kind: string) {
    if (same(before, this.content)) return;
    const after = this.snapshot(),
      at = Date.now(),
      last = this.history.at(-1);
    if (
      last &&
      last.id === id &&
      last.kind === kind &&
      ['insertText', 'deleteContentBackward', 'deleteContentForward'].includes(kind) &&
      at - last.at < 750 &&
      same(last.after, before)
    ) {
      last.after = after;
      last.at = at;
    } else this.history.push({before, after, id, selection, kind, at});
    if (this.history.length > 200) this.history.shift();
    this.redoStack = [];
    this.syncHistory();
    this.changed();
  }
  private changed() {
    this.dirty = true;
    this.generation++;
    this.token = operation();
    this.status.textContent = this.conflicted ? 'Changed elsewhere · local draft retained' : 'Saving…';
    const entry = {
      key: this.key,
      token: this.token,
      base: this.draft.entity_version,
      content: this.snapshot()
    };
    void journal(this.key, entry).catch(report);
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.flush().catch(report), 500);
  }
  private boundaries(id: number) {
    const item = this.mounted.get(id);
    if (!item) return;
    const splits = this.passage(id)?.split_offsets ?? [],
      joined = this.content.join_after.includes(id);
    const tool = (icon: 'split' | 'merge', label: string, act: () => void) => {
      const control = button('', act, 'quiet');
      control.append(drawIcon(icon), el('span', '', label));
      return control;
    };
    const split = tool('split', 'Split here', () => {
      const selection = capture(item.node);
      if (!selection)
        throw new Error('Click in this passage where the new one should begin, then press Split here.');
      const text = readText(item.node),
        at = splitPoint(text, splits, selection);
      if (at === null)
        throw new Error(
          splits.includes(selection.end)
            ? 'This passage already splits there.'
            : 'A split needs text on both sides of it.'
        );
      const before = this.snapshot();
      this.setPassage(
        id,
        text,
        [...new Set([...splits, at])].sort((a, b) => a - b)
      );
      this.record(before, id, selection, 'boundary');
      this.draw(id);
      restoreSelection(item.node, {start: at, end: at, text: ''});
    });
    split.onmousedown = event =>
      event.preventDefault(); /* An original source object keeps its boundaries: the library refuses to split or join it, so neither is offered. */
    const fixed = !!this.viewport?.fixedBoundaries(id),
      next = this.viewport?.neighbour(id, 1);
    split.disabled = fixed;
    split.title = fixed
      ? 'Original source objects keep their boundaries.'
      : 'The text after the caret, or after the selection, becomes a new passage.';
    const join = tool('merge', joined ? 'Keep separate' : 'Merge with next', () => {
      const before = this.snapshot();
      this.content.join_after = this.content.join_after.filter(i => i !== id);
      if (!joined) this.content.join_after.push(id);
      this.content.join_after.sort((a, b) => a - b);
      this.record(before, id, capture(item.node), 'boundary');
      this.boundaries(id);
    });
    join.disabled = !joined && (!next || fixed || !!this.viewport?.fixedBoundaries(next));
    if (!joined && next && (fixed || this.viewport?.fixedBoundaries(next)))
      join.title = 'Original source objects keep their boundaries.';
    item.controls.replaceChildren(split, join);
    if (splits.length) {
      const clear = button('Undo split', () => this.unsplit(id), 'quiet');
      item.controls.append(clear, el('small', 'muted', `Becomes ${splits.length + 1} passages`));
    }
    item.row.toggleAttribute('data-joined', joined);
    if (joined) item.controls.append(el('small', 'muted', `Becomes one with passage ${next ?? id + 1}`));
    const text = this.passage(id)?.text;
    item.was.hidden = text === undefined || text === item.original;
    item.was.replaceChildren(el('small', 'muted', 'Before'), el('span', 'tibetan', item.original));
    (item.was.lastChild as HTMLElement).lang = 'bo';
  }
  private render() {
    for (const id of this.mounted.keys()) this.draw(id);
    this.syncHistory();
  }
  async undo(redo = false) {
    if (this.composing.size || this.conflicted) return;
    const from = redo ? this.redoStack : this.history,
      to = redo ? this.history : this.redoStack;
    const change = from.pop();
    if (!change) return;
    to.push(change);
    this.syncHistory();
    this.content = structuredClone(redo ? change.after : change.before);
    this.render();
    this.changed();
    if (change.id) {
      await this.viewport?.jump(change.id);
      const node = this.mounted.get(change.id)?.node;
      node?.focus({preventScroll: true});
      if (node && change.selection) restoreSelection(node, change.selection);
    }
  }
  async flush(): Promise<void> {
    clearTimeout(this.timer);
    if (this.composing.size) {
      await new Promise<void>(resolve => this.compositionDone.push(resolve));
      return this.flush();
    }
    await this.viewport?.flush();
    if (this.flight) {
      await this.flight;
      if (this.dirty) return this.flush();
      return;
    }
    if (this.conflicted) throw new Error('Resolve the source draft conflict before leaving it.');
    if (!this.dirty) return;
    const generation = this.generation,
      token = this.token,
      content = this.snapshot();
    this.flight = (async () => {
      try {
        const result = await api<SourceDraftState>(this.path, 'PUT', {
          operation_id: operation(),
          expected_revision: this.draft.entity_version,
          client_id: clientId,
          ...content,
          replace_passages: true
        });
        this.draft = result;
        if (generation === this.generation) {
          this.dirty = false;
          await journal(this.key, null, token);
          if (generation === this.generation) this.status.textContent = 'Draft saved';
        }
        this.retry.hidden = true;
        if (this.alive) this.saved();
      } catch (error) {
        this.conflicted =
          error instanceof ApiError && ['DRAFT_CONFLICT', 'REVISION_CONFLICT'].includes(error.code);
        this.retry.hidden = this.conflicted;
        this.status.textContent = this.conflicted
          ? 'Changed elsewhere · local draft retained'
          : 'Not saved to library · kept in this browser';
        this.stored = await journal(this.key);
        this.recovery.hidden = false;
        throw error;
      } finally {
        this.flight = null;
      }
    })();
    await this.flight;
    if (this.dirty) return this.flush();
  }
  /** A local copy made before the editor knew original objects keep their boundaries may split or join one: those
   * changes are left out, and said so, so every later save is not refused for them. */
  private keepObjects(content: Content): Content {
    const fixed = (id?: number) => !!this.viewport?.fixedBoundaries(id);
    const joins = content.join_after.filter(id => !fixed(id) && !fixed(this.viewport?.neighbour(id, 1)));
    const passages = content.passages
      .map(p => (fixed(p.segment_id) && p.split_offsets.length ? {...p, split_offsets: []} : p))
      .filter(
        p =>
          p.text !== this.originals.get(p.segment_id) ||
          p.split_offsets.length ||
          !this.originals.has(p.segment_id)
      );
    if (
      joins.length !== content.join_after.length ||
      passages.some((p, i) => p !== content.passages[i]) ||
      passages.length !== content.passages.length
    )
      notify(
        'Original source objects keep their boundaries, so the local copy’s splits or joins of them were left out.'
      );
    return {...content, join_after: joins, passages};
  }
  private async recover() {
    const current = await api<SourceDraftState>(this.path);
    const pending = await journal(this.key);
    if (!pending) {
      this.recovery.hidden = true;
      return;
    }
    const modal = dialog('Recover source draft', true);
    modal.append(
      el('p', 'muted', 'Compare the saved draft and local copy. Restoring creates a draft revision.')
    );
    const ids = [...new Set([...current.passages, ...pending.content.passages].map(p => p.segment_id))].sort(
      (a, b) => a - b
    );
    for (const id of ids) {
      const block = el('section', 'source-recovery-comparison');
      block.append(
        el('h3', '', `Passage ${id}`),
        el('small', 'eyebrow', 'SAVED'),
        el(
          'div',
          'tibetan',
          current.passages.find(p => p.segment_id === id)?.text ?? 'Unchanged from base source'
        ),
        el('small', 'eyebrow', 'LOCAL'),
        el(
          'div',
          'tibetan',
          pending.content.passages.find(p => p.segment_id === id)?.text ?? 'Unchanged from base source'
        )
      );
      modal.append(block);
    }
    modal.append(
      button(
        'Restore local source draft',
        async () => {
          if (current.state !== 'editing') throw new Error('Source draft closed. Local copy retained.');
          this.draft = current;
          this.content = this.keepObjects(structuredClone(pending.content));
          this.conflicted = false;
          this.render();
          this.changed();
          await this.flush();
          this.recovery.hidden = true;
          modal.close();
        },
        'primary'
      ),
      button(
        'Use saved source draft',
        async () => {
          this.draft = current;
          this.content = this.fromDraft(current);
          this.dirty = false;
          this.conflicted = false;
          this.render();
          await journal(this.key, null);
          this.recovery.hidden = true;
          this.status.textContent = 'Draft saved';
          modal.close();
          if (current.state !== 'editing') await this.close();
        },
        'quiet'
      )
    );
  }
  /** What the draft did, as its reason until the editor gives another; a split or a merge in Translate records its own
   * the same way. */
  private changeReason() {
    const {passages, join_after} = this.content,
      list = (found: SourcePassage[]) =>
        `passage${found.length > 1 ? 's' : ''} ${new Intl.ListFormat('en-GB').format(found.map(p => String(p.segment_id)))}`,
      corrected = passages.filter(p => p.text !== this.originals.get(p.segment_id)),
      split = passages.filter(p => p.split_offsets.length);
    return [
      ...(corrected.length ? [`Corrected ${list(corrected)}.`] : []),
      ...(split.length ? [`Split ${list(split)}.`] : []),
      ...join_after.map(id => `Merged passages ${id} and ${id + 1}.`)
    ].join(' ');
  }
  async preview() {
    if (!this.changedAnything) throw new Error('Nothing has changed yet.');
    await this.flush();
    const modal = dialog('Finish editing the Tibetan', true);
    const reason = input(this.content.reason.trim() || this.changeReason()),
      name = input(this.content.name);
    const summary = el('p', ''),
      rows = el('div', 'source-segment-preview'),
      nav = el('div', 'panel-actions'),
      all = el('details'),
      heading = el('summary', '', 'See every passage');
    all.append(heading, rows, nav);
    const load = async (after = 0) => {
      const result = await api<{
        total: number;
        segmentation_pending: boolean;
        rows: {segment: Segment; parent_segment_ids: number[]}[];
        next_after: number | null;
      }>(this.path + '/preview?after=' + after);
      if (!modal.isConnected) return;
      const was = this.viewport?.total;
      summary.textContent = result.segmentation_pending
        ? 'The text is divided into passages after you finish.'
        : was && was !== result.total
          ? `${passages(was)} become ${result.total}.`
          : `The text keeps its ${passages(result.total)}.`;
      rows.replaceChildren();
      for (const row of result.rows) {
        const item = el('section'),
          from = row.parent_segment_ids.join(', ');
        item.append(
          el(
            'small',
            'muted',
            `Passage ${row.segment.segment_id}` +
              (from === String(row.segment.segment_id) ? '' : ` · was ${from}`)
          ),
          el('div', 'tibetan', row.segment.source_text)
        );
        rows.append(item);
      }
      nav.replaceChildren();
      if (after) nav.append(button('First passages', () => load(), 'quiet'));
      if (result.next_after) nav.append(button('More passages', () => load(result.next_after!), 'quiet'));
    };
    await load();
    modal.append(
      summary,
      el(
        'p',
        'muted',
        'The passages you changed, and the ones beside them, are translated again. Every other passage keeps its English. The Tibetan and translation you have now are kept too.'
      ),
      ...(this.content.join_after.length || this.content.passages.some(p => p.split_offsets.length)
        ? [
            el(
              'p',
              'muted',
              'To split or merge passages and keep their English, use Split and Merge in Translate instead.'
            )
          ]
        : []),
      all,
      field('Reason for the change', reason),
      field('Name of the corrected source', name),
      dialogActions(
        button(
          'Finish and translate',
          async () => {
            const before = this.snapshot();
            this.content.reason = reason.value.trim() || this.changeReason();
            this.content.name = name.value.trim() || this.content.name;
            this.record(before, null, null, 'metadata');
            await this.flush();
            const result = await api<{carry_forward?: {carried: number; translate: number}[]}>(
              this.path + '/finish',
              'POST',
              {operation_id: operation(), expected_revision: this.draft.entity_version}
            );
            await journal(this.key, null);
            modal.close();
            await this.close();
            const carry = result.carry_forward ?? [];
            if (carry.some(item => item.carried)) notify(carryNotice(carry));
          },
          'primary'
        )
      )
    );
  }
  /** The first passage the draft changes; it keeps its number when the draft is finished. */
  get place(): number | undefined {
    const ids = [...this.content.passages.map(p => p.segment_id), ...this.content.join_after];
    return ids.length ? Math.min(...ids) : undefined;
  }
  private get changedAnything() {
    return this.content.passages.length > 0 || this.content.join_after.length > 0;
  }
  private syncHistory() {
    if (this.undoButton && this.redoButton) {
      this.undoButton.disabled = !this.history.length;
      this.redoButton.disabled = !this.redoStack.length;
      for (const control of [this.finishButton!, this.discardButton!]) {
        control.disabled = !this.changedAnything;
        control.title = this.changedAnything ? '' : 'Nothing has changed yet';
      }
    }
  }
  /** Discarding asks first, as Archive edition and Archive project do (cohesion C29): it discards the whole draft. */
  private confirmAbandon() {
    const modal = dialog('Discard your changes?');
    modal.append(
      el('p', '', 'The Tibetan goes back to what it was when you opened it here.'),
      dialogActions(
        button(
          'Discard changes',
          async () => {
            modal.close();
            await this.abandon();
          },
          'primary'
        )
      )
    );
  }
  private async abandon() {
    await this.flush();
    await api(this.path + '/abandon', 'POST', {
      operation_id: operation(),
      expected_revision: this.draft.entity_version
    });
    await journal(this.key, null);
    await this.close();
  }
  dispose() {
    this.alive = false;
    clearTimeout(this.timer);
    this.viewport?.dispose();
    this.scroll.classList.remove('source-edit-workspace');
  }
}
