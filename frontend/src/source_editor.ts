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
  private name = input();
  private reason = input();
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
    this.name.value = this.content.name;
    this.reason.value = this.content.reason;
    this.name.oninput = () => this.metadata();
    this.reason.oninput = () => this.metadata();
    this.status.role = 'status';
    this.status.textContent = 'Source draft · autosaved';
    this.recovery.hidden = true;
    this.retry.hidden = true;
    // One action bar: Abandon apart at the left, the editing commands, then Finish last, which opens the passages' preview
    // (one button for it, cohesion C28). Undo and redo wait for something to undo or redo, as Guidelines' do (C27). Where
    // the draft stands is the place's save line (statusNode), not one more item in this row.
    this.undoButton = button('Undo source edit', () => this.undo(), 'quiet');
    this.redoButton = button('Redo source edit', () => this.undo(true), 'quiet');
    this.syncHistory();
    const commands = actionBar(
      apart(button('Abandon source draft', () => this.confirmAbandon(), 'quiet')),
      this.undoButton,
      this.redoButton,
      this.recovery,
      this.retry,
      button('Finish source edit', () => this.preview(), 'primary')
    );
    commands.classList.add('source-edit-commands');
    this.toolbar.append(
      el(
        'p',
        'muted',
        'Click where a passage should break and press Split here. Merge with next joins it to the one below. The translation changes only when you finish; ✕ at the top right goes back to it and keeps this draft.'
      ),
      field('Source name', this.name),
      field('Editorial reason', this.reason),
      commands
    );
    this.viewport = new TextViewport(
      this.host,
      {...this.edition, name: this.content.name},
      this.libraryId,
      async () => {},
      async () => {},
      {
        dataPath: this.path,
        label: 'Source draft · base source comparison',
        mount: (row, unit) => this.row(row, unit),
        update: row => row,
        retain: id =>
          this.composing.has(id) ||
          !!this.mounted.get(id)?.node.contains(document.activeElement) ||
          (this.dirty && !!this.passage(id)),
        release: id => this.mounted.delete(id)
      }
    );
    await this.viewport.mount();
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
    const left = el('div', 'source-edit-column'),
      right = el('div', 'source-edit-column');
    const node = el('div', 'source-text tibetan source-edit-text editable');
    node.contentEditable = 'true';
    node.role = 'textbox';
    node.ariaMultiLine = 'true';
    node.lang = 'bo';
    node.dataset.side = 'source';
    node.dataset.readerPart = 'source';
    node.setAttribute('aria-label', `Source draft passage ${id}`);
    node.textContent = this.passage(id)?.text ?? data.segment.source_text;
    const controls = el('div', 'source-boundary-controls');
    left.append(el('small', 'eyebrow', `DRAFT · ${id}`), node, controls);
    const base = el('div', 'source-text tibetan', data.segment.source_text);
    base.lang = 'bo';
    base.dataset.readerPart = 'target';
    right.append(el('small', 'eyebrow', 'BASE SOURCE · READ ONLY'), base);
    row.append(left, right);
    this.mounted.set(id, {node, row, original: data.segment.source_text, controls});
    this.boundaries(id);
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
    const text = readText(item.node);
    const previous = this.passage(id);
    this.setPassage(id, text, previous?.text === text ? previous.split_offsets : []);
    this.pendingBefore.delete(id);
    this.record(before.content, id, before.selection, before.kind);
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
    this.status.textContent = this.conflicted
      ? 'Changed elsewhere · local draft retained'
      : 'Saving source draft…';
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
  private metadata() {
    const before = this.snapshot();
    this.content.name = this.name.value;
    this.content.reason = this.reason.value;
    this.record(before, null, null, 'metadata');
  }
  private boundaries(id: number) {
    const item = this.mounted.get(id);
    if (!item) return;
    const splits = this.passage(id)?.split_offsets ?? [],
      joined = this.content.join_after.includes(id);
    const split = button('Split here', () => {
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
      this.boundaries(id);
    });
    split.onmousedown = event =>
      event.preventDefault(); /* An original source object keeps its boundaries: the library refuses to split or join it, so neither is offered. */
    const fixed = !!this.viewport?.fixedBoundaries(id),
      next = this.viewport?.neighbour(id, 1);
    split.disabled = fixed;
    split.title = fixed
      ? 'Original source objects keep their boundaries.'
      : 'The text after the caret, or after the selection, becomes a new passage.';
    const join = button(joined ? 'Keep separate' : 'Merge with next', () => {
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
      item.controls.append(
        button(
          'Clear splits',
          () => {
            const before = this.snapshot();
            this.setPassage(id, readText(item.node), []);
            this.record(before, id, capture(item.node), 'boundary');
            this.boundaries(id);
          },
          'quiet'
        )
      );
      const preview = el('div', 'source-split-preview');
      const chars = Array.from(readText(item.node)),
        cuts = [0, ...splits, chars.length];
      for (let i = 1; i < cuts.length; i++)
        preview.append(el('div', 'tibetan', chars.slice(cuts[i - 1], cuts[i]).join('')));
      item.controls.append(
        el('small', 'muted', `Becomes ${splits.length + 1} passages when you finish.`),
        preview
      );
    }
    if (joined)
      item.controls.append(
        el(
          'small',
          'muted',
          'Merges with the next passage when you finish; the spacing and punctuation between them are kept.'
        )
      );
  }
  private render() {
    this.name.value = this.content.name;
    this.reason.value = this.content.reason;
    for (const [id, item] of this.mounted) {
      item.node.textContent = this.passage(id)?.text ?? item.original;
      this.boundaries(id);
    }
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
          if (generation === this.generation) this.status.textContent = 'Source draft saved';
        }
        this.retry.hidden = true;
        if (this.alive) this.saved();
      } catch (error) {
        this.conflicted =
          error instanceof ApiError && ['DRAFT_CONFLICT', 'REVISION_CONFLICT'].includes(error.code);
        this.retry.hidden = this.conflicted;
        this.status.textContent = this.conflicted
          ? 'Changed elsewhere · local draft retained'
          : 'Not saved to library · draft stored in this browser';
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
          this.status.textContent = 'Source draft saved';
          modal.close();
          if (current.state !== 'editing') await this.close();
        },
        'quiet'
      )
    );
  }
  /** What a draft that only splits and merges passages did, as its reason until the editor gives another; merging in
   * Translate records its own the same way. Empty once a word changed: only the editor knows why. */
  private boundaryReason() {
    const {passages, join_after} = this.content;
    if (passages.some(p => p.text !== this.originals.get(p.segment_id))) return '';
    const split = passages.map(p => String(p.segment_id)),
      list = new Intl.ListFormat('en-GB').format(split);
    return [
      ...(split.length ? [`Split passage${split.length > 1 ? 's' : ''} ${list}.`] : []),
      ...join_after.map(id => `Merged passages ${id} and ${id + 1}.`)
    ].join(' ');
  }
  async preview() {
    this.metadata();
    if (!this.content.passages.length && !this.content.join_after.length)
      throw new Error('Nothing has changed yet. Split, merge or edit a passage first.');
    await this.flush();
    const modal = dialog('Review passages', true);
    // Finishing needs a reason: one not given yet is asked for here, where the finishing happens.
    const reason = this.content.reason.trim() ? null : input(this.boundaryReason());
    const summary = el('p', 'muted'),
      rows = el('div', 'source-segment-preview'),
      nav = el('div', 'panel-actions');
    modal.append(summary, rows, nav);
    const load = async (after = 0) => {
      const result = await api<{
        total: number;
        source_scalars: number;
        segmentation_pending: boolean;
        rows: {segment: Segment; parent_segment_ids: number[]}[];
        next_after: number | null;
      }>(this.path + '/preview?after=' + after);
      if (!modal.isConnected) return;
      summary.textContent = result.segmentation_pending
        ? `${result.source_scalars} Tibetan characters · passage division pending`
        : `${result.total} passages · ${result.source_scalars} Tibetan characters`;
      rows.replaceChildren();
      for (const row of result.rows) {
        const item = el('section');
        item.append(
          el('small', 'eyebrow', `NEW ${row.segment.segment_id} · FROM ${row.parent_segment_ids.join(', ')}`),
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
      el(
        'p',
        'muted',
        'Finishing creates a source version. Existing translations stay with their source version. Unchanged passages keep their English; changed passages and their neighbours are translated again.'
      ),
      ...(reason
        ? [field('Editorial reason', reason, 'Why the source changed, kept with the new source version.')]
        : []),
      button(
        'Finish and translate',
        async () => {
          if (reason) {
            if (!reason.value.trim()) {
              reason.focus();
              throw new Error('Say why the source changed, then finish.');
            }
            this.reason.value = reason.value;
            this.metadata();
          }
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
    );
  }
  private syncHistory() {
    if (this.undoButton && this.redoButton) {
      this.undoButton.disabled = !this.history.length;
      this.redoButton.disabled = !this.redoStack.length;
    }
  }
  /** Abandon asks first, as Archive edition and Archive project do (cohesion C29): it discards the whole draft. */
  private confirmAbandon() {
    const modal = dialog('Abandon this source draft?');
    modal.append(
      el('p', '', 'Every change in this draft is discarded. The source stays as it was.'),
      dialogActions(
        button(
          'Abandon source draft',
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
