import {accountDatabase} from './account';
import {api, ApiError, clientId, operation, report} from './client';
import {
  capture,
  extractMarks,
  insertPlainText,
  readText,
  renderText,
  restoreSelection,
  type TextSelection
} from './text';
import type {PassageStatus} from './passage_state';
import type {Alignment, Draft, Mark, Pair, Row} from './types';

interface EditState {
  text: string;
  marks: Mark[];
  alignment: Alignment[] | null;
  source: string | null;
  selection: TextSelection | null;
}
interface Change {
  before: EditState;
  after: EditState;
  kind: string;
  at: number;
}
interface History {
  undo: Change[];
  redo: Change[];
}
const histories = new Map<string, History>();
interface Entry {
  key: string;
  segment: number;
  history: History;
  change: Change;
}
const editions = new Map<string, {undo: Entry[]; redo: Entry[]}>();
export function undoPassage(edition: string, redo = false) {
  const stack = editions.get(edition)?.[redo ? 'redo' : 'undo'];
  while (stack?.length) {
    const entry = stack.at(-1)!;
    if (
      histories.get(entry.key) === entry.history &&
      entry.history[redo ? 'redo' : 'undo'].includes(entry.change)
    )
      return entry.segment;
    stack.pop();
  }
  return null;
}
interface SaveAttempt {
  op: string;
  state: EditState;
  action: 'edit' | 'undo' | 'redo';
  sequence: number;
  revision: number;
  client: string;
}
export interface Pending {
  client?: string;
  library?: string;
  attempt?: SaveAttempt;
  key: string;
  editionId: string;
  segmentId: number;
  text: string;
  marks?: Mark[];
  alignment?: Alignment[] | null;
  source?: string | null;
  baseRevision: number;
  sequence: number;
  savedAt: number;
}
const openDb = new Promise<IDBDatabase>((resolve, reject) => {
  const request = indexedDB.open(accountDatabase('kanava-drafts'), 1);
  request.onupgradeneeded = () => request.result.createObjectStore('pending', {keyPath: 'key'});
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});
async function persist(value: Pending | string) {
  const db = await openDb;
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction('pending', 'readwrite');
    if (typeof value === 'string') tx.objectStore('pending').delete(value);
    else tx.objectStore('pending').put(value);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
export async function pendingDrafts(): Promise<Pending[]> {
  const db = await openDb;
  return new Promise((resolve, reject) => {
    const request = db.transaction('pending').objectStore('pending').getAll();
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
const content = (state: EditState) =>
  JSON.stringify([
    state.text,
    state.marks.map(m => JSON.stringify([m.start, m.end, m.kind, m.href ?? null])).sort(),
    // Typing clears links to null. With matching off the same draft comes back with an empty
    // list. Treat both as no links so remounting a saved passage keeps its undo history.
    state.alignment
      ?.map(g =>
        JSON.stringify([
          [...g.source_token_ids].sort((a, b) => a - b),
          [...g.target_token_ids].sort((a, b) => a - b),
          g.kind,
          g.reason,
          g.transliteration_tag,
          g.transliteration_profile_ref
        ])
      )
      .sort() ?? [],
    state.source
  ]);
export class DraftSession {
  sequence: number;
  revision: number;
  draft: Draft | null;
  head: Pair | null;
  composing = false;
  dirty = false;
  conflicted = false;
  failed = false;
  private timer?: number;
  private flight: Promise<void> | null = null;
  private generation = 0;
  private attempt?: SaveAttempt;
  private stable: EditState;
  private before: EditState | null = null;
  private inputKind = '';
  private action: 'edit' | 'undo' | 'redo' = 'edit';
  private compositionDone: (() => void)[] = [];
  private history: History;
  constructor(
    public editionId: string,
    public row: Row,
    public node: HTMLElement,
    readonly status: PassageStatus,
    private onSaved: (draft: Draft) => void,
    private library = ''
  ) {
    this.draft = row.draft;
    this.head = row.head;
    this.sequence = row.draft?.sequence ?? 0;
    this.revision = row.head?.revision ?? 0;
    renderText(node, row.draft?.text ?? row.head?.target_text ?? '', row.draft?.marks ?? row.marks ?? []);
    this.stable = {
      text: readText(node),
      marks: extractMarks(node),
      alignment: structuredClone(row.draft ? row.draft.alignment : (row.head?.alignment ?? null)),
      source: row.draft?.source_token_snapshot_id ?? row.head?.source_token_snapshot_id ?? null,
      selection: null
    };
    this.history = histories.get(this.key) ?? {undo: [], redo: []};
    const last = this.history.undo.at(-1)?.after;
    if (last && content(last) !== content(this.stable)) this.history = {undo: [], redo: []};
    histories.set(this.key, this.history);
    if (!editions.has(this.editionId)) editions.set(this.editionId, {undo: [], redo: []});
    if (histories.size > 500) histories.delete(histories.keys().next().value!);
    node.addEventListener('compositionstart', () => {
      this.before = this.snapshot();
      this.composing = true;
      clearTimeout(this.timer);
    });
    node.addEventListener('compositionend', () => {
      this.composing = false;
      this.inputKind = 'composition';
      this.changed();
      this.compositionDone.splice(0).forEach(done => done());
    });
    node.addEventListener('input', () => {
      if (!this.composing) this.changed();
    });
    node.addEventListener('beforeinput', event => {
      if (this.composing || event.isComposing) return;
      if (event.inputType === 'historyUndo' || event.inputType === 'historyRedo') {
        event.preventDefault();
        node.dispatchEvent(new CustomEvent('kanava:undo', {detail: event.inputType === 'historyRedo'}));
        return;
      }
      this.before = this.snapshot();
      this.inputKind = event.inputType;
      if (event.inputType === 'insertLineBreak') {
        event.preventDefault();
        document.execCommand('insertText', false, '\n');
        return;
      }
      if (event.inputType === 'insertParagraph') {
        event.preventDefault();
        node.dispatchEvent(new CustomEvent('kanava:next-passage'));
      }
    });
    node.addEventListener('paste', event => {
      if (this.composing) return;
      this.before = this.snapshot();
      this.inputKind = 'paste';
      event.preventDefault();
      insertPlainText(node, event.clipboardData?.getData('text/plain') ?? '');
    });
    node.addEventListener('blur', () => {
      if (!this.composing) void this.flush().catch(report);
    });
  }
  private get key() {
    return `${this.editionId}:${this.row.segment.segment_id}`;
  }
  private get journalKey() {
    return `${this.library}:${clientId}:${this.key}`;
  }
  private snapshot(): EditState {
    return {
      text: readText(this.node),
      marks: extractMarks(this.node),
      alignment: structuredClone(this.stable?.alignment ?? null),
      source: this.stable?.source ?? null,
      selection: capture(this.node)
    };
  }
  private remember(before: EditState, after: EditState, kind: string) {
    if (content(before) === content(after)) return;
    const last = this.history.undo.at(-1),
      time = Date.now();
    const edition = editions.get(this.editionId)!;
    const group =
      edition.undo.at(-1)?.change === last &&
      ['insertText', 'deleteContentBackward', 'deleteContentForward'].includes(kind) &&
      last?.kind === kind &&
      time - last.at < 750 &&
      last.after.selection?.end === before.selection?.start &&
      content(last.after) === content(before);
    if (group) {
      last.after = structuredClone(after);
      last.at = time;
    } else {
      const change = {before: structuredClone(before), after: structuredClone(after), kind, at: time};
      this.history.undo.push(change);
      edition.undo.push({key: this.key, segment: this.row.segment.segment_id, history: this.history, change});
      if (edition.undo.length > 500) edition.undo.shift();
    }
    if (this.history.undo.length > 200) this.history.undo.shift();
    this.history.redo = [];
    edition.redo = [];
  }
  changed(record = true, retainMapping = false) {
    if (this.composing) return;
    const before = this.before ?? this.stable;
    const after = this.snapshot();
    if (!retainMapping && after.text !== this.stable.text) after.alignment = null;
    if (record) {
      this.action = 'edit';
      this.remember(before, after, this.inputKind);
    }
    this.before = null;
    this.inputKind = '';
    this.stable = after;
    this.dirty = true;
    this.generation++;
    this.failed = false;
    this.status.set({activity: 'saving'});
    void this.journal().catch(report);
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.flush().catch(report), 500);
  }
  private journal() {
    return persist({
      key: this.journalKey,
      client: clientId,
      library: this.library,
      attempt: this.attempt ? structuredClone(this.attempt) : undefined,
      editionId: this.editionId,
      segmentId: this.row.segment.segment_id,
      text: this.stable.text,
      marks: this.stable.marks,
      alignment: this.stable.alignment,
      source: this.stable.source,
      sequence: this.sequence,
      baseRevision: this.revision,
      savedAt: Date.now()
    });
  }
  undo(redo = false) {
    if (this.composing || this.conflicted) return;
    const from = redo ? this.history.redo : this.history.undo,
      to = redo ? this.history.undo : this.history.redo;
    const change = from.pop();
    if (!change) return;
    const edition = editions.get(this.editionId)!;
    const stack = redo ? edition.redo : edition.undo;
    const entry = stack.pop();
    if (entry?.change === change) (redo ? edition.undo : edition.redo).push(entry);
    to.push(change);
    this.stable = structuredClone(redo ? change.after : change.before);
    this.before = null;
    this.action = redo ? 'redo' : 'undo';
    renderText(this.node, this.stable.text, this.stable.marks);
    this.node.focus({preventScroll: true});
    if (this.stable.selection) restoreSelection(this.node, this.stable.selection);
    this.changed(false, true);
  }
  get sourceSnapshot() {
    return this.stable.source;
  }
  setAlignment(groups: Alignment[], source: string) {
    if (this.composing || this.conflicted)
      throw new Error('Resolve the current text input before editing its alignment.');
    this.before = this.snapshot();
    this.inputKind = 'alignment';
    this.stable.alignment = structuredClone(groups);
    this.stable.source = source;
    this.changed(true, true);
  }
  format(command: 'bold' | 'italic' | 'createLink' | 'unlink', value?: string) {
    if (this.composing || this.conflicted) return;
    this.before = this.snapshot();
    this.inputKind = 'format';
    document.execCommand(command, false, value);
  }
  recover(pending: Pending) {
    this.attempt = pending.attempt ? structuredClone(pending.attempt) : undefined;
    this.before = this.snapshot();
    this.inputKind = 'recovery';
    this.stable.alignment = pending.alignment ?? null;
    this.stable.source = pending.source ?? this.stable.source;
    renderText(this.node, pending.text, pending.marks ?? []);
    this.changed(true, true);
  }
  async flush(): Promise<void> {
    clearTimeout(this.timer);
    if (this.composing) {
      await new Promise<void>(resolve => this.compositionDone.push(resolve));
      return this.flush();
    }
    if (this.conflicted) return;
    if (this.flight) {
      await this.flight;
      if (this.dirty) await this.flush();
      return;
    }
    if (!this.dirty && !this.attempt) return;
    this.attempt ??= {
      op: operation(),
      state: structuredClone(this.stable),
      action: this.action,
      sequence: this.sequence,
      revision: this.revision,
      client: clientId
    };
    const sent = this.attempt,
      state = sent.state,
      generation = content(this.stable) === content(state) ? this.generation : -1;
    this.flight = (async () => {
      try {
        // Persist the exact submitted checkpoint before making a request. A
        // lost acknowledgement can then be reconciled after retry or reload.
        await this.journal();
        const draft = await api<Draft>(
          `/editions/${this.editionId}/segments/${this.row.segment.segment_id}/draft`,
          'PUT',
          {
            client_id: sent.client,
            operation_id: sent.op,
            expected_sequence: sent.sequence,
            expected_parent_revision: sent.revision,
            text: state.text,
            source_token_snapshot_id: state.source,
            alignment: state.alignment,
            marks: state.marks,
            origin: 'human',
            provenance_ref: null,
            action: sent.action
          },
          sent.op
        );
        this.attempt = undefined;
        if (draft.sequence < this.sequence || draft.base_revision < this.revision)
          throw new ApiError(
            'DRAFT_CONFLICT',
            'This text was saved before a newer version. Compare it with the text kept in this browser.',
            409
          );
        this.sequence = draft.sequence;
        this.draft = draft;
        this.row.draft = draft;
        this.failed = false;
        if (state.source === null && draft.source_token_snapshot_id !== null) {
          const signature = content(state);
          for (const change of [...this.history.undo, ...this.history.redo])
            for (const side of ['before', 'after'] as const)
              if (content(change[side]) === signature) change[side].source = draft.source_token_snapshot_id;
          if (this.stable.source === null) this.stable.source = draft.source_token_snapshot_id;
        }
        if (generation === this.generation) {
          this.dirty = false;
          this.action = 'edit';
          await persist(this.journalKey);
          if (generation === this.generation)
            this.status.set({activity: 'saved', stage: 'draft', aligned: draft.alignment_valid});
        } else await this.journal();
        this.onSaved(draft);
      } catch (error) {
        // A definitive rejection can be corrected; an uncertain outcome must
        // keep its operation identity and original payload for reconciliation.
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) this.attempt = undefined;
        this.conflicted = error instanceof ApiError && error.code === 'DRAFT_CONFLICT';
        this.failed = !this.conflicted;
        this.status.set({activity: this.conflicted ? 'conflict' : 'failed'});
        await this.journal().catch(report);
        this.node.dispatchEvent(new Event('kanava:save-conflict'));
        throw error;
      } finally {
        this.flight = null;
      }
    })();
    await this.flight;
    if (this.dirty && !this.conflicted) await this.flush();
  }
  receive(row: Row) {
    if ((row.head?.revision ?? 0) < this.revision || (row.draft?.sequence ?? 0) < this.sequence) return;
    if ((row.head?.revision ?? 0) === this.revision && (row.draft?.sequence ?? 0) === this.sequence) return;
    if (
      this.composing ||
      this.dirty ||
      this.conflicted ||
      document.activeElement === this.node ||
      getSelection()?.containsNode(this.node, true)
    )
      return;
    this.rebase(row);
    this.row.head = row.head;
    this.row.draft = row.draft;
    renderText(
      this.node,
      row.draft?.text ?? row.head?.target_text ?? '',
      row.draft?.marks ?? row.marks ?? []
    );
    this.stable = {
      ...this.snapshot(),
      alignment: structuredClone(row.draft ? row.draft.alignment : (row.head?.alignment ?? null)),
      source: row.draft?.source_token_snapshot_id ?? row.head?.source_token_snapshot_id ?? null
    };
    this.history.undo = [];
    this.history.redo = [];
    this.status.set({
      activity: '',
      stage: row.draft ? 'draft' : row.head ? 'translated' : 'untranslated',
      aligned: row.draft?.alignment_valid ?? true
    });
  }
  review(ready: boolean) {
    if (this.dirty || this.composing || this.conflicted || this.failed) return;
    if (ready) this.status.set({stage: 'ready'});
    else if (this.status.stage === 'ready')
      this.status.set({stage: this.draft ? 'draft' : this.head ? 'translated' : 'untranslated'});
  }
  rebase(state: Row) {
    this.attempt = undefined;
    this.head = state.head;
    this.revision = state.head?.revision ?? 0;
    this.draft = state.draft;
    this.sequence = state.draft?.sequence ?? 0;
    this.conflicted = false;
  }
  replace(draft: Draft, head?: Pair) {
    if (this.dirty || this.composing || this.conflicted) {
      this.conflicted = true;
      this.status.set({activity: 'incoming'});
      this.node.dispatchEvent(new Event('kanava:save-conflict'));
      return false;
    }
    const before = this.snapshot();
    if (head) {
      this.head = head;
      this.revision = head.revision;
    }
    this.draft = draft;
    this.sequence = draft.sequence;
    this.dirty = false;
    this.conflicted = false;
    renderText(this.node, draft.text, draft.marks);
    this.stable = {
      ...this.snapshot(),
      alignment: structuredClone(draft.alignment),
      source: draft.source_token_snapshot_id
    };
    this.remember(before, this.stable, 'applied edit');
    this.status.set({activity: 'saved', stage: 'draft', aligned: draft.alignment_valid});
    this.row.draft = draft;
    if (head) this.row.head = head;
    return true;
  }
  dispose() {
    clearTimeout(this.timer);
  }
}

/** A successfully recovered copy may be cleared only if no newer local edit replaced it. */
export async function forgetPending(value: Pending) {
  const db = await openDb;
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction('pending', 'readwrite'),
      store = tx.objectStore('pending'),
      request = store.get(value.key);
    request.onsuccess = () => {
      if (JSON.stringify(request.result) === JSON.stringify(value)) store.delete(value.key);
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
