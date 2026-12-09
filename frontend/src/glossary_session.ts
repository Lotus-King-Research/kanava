import {accountDatabase} from './account';
import {api, ApiError, clientId, operation} from './client';
import {
  gridDiff,
  overlayChanges,
  equalCells,
  type GridRow,
  type GridPatch,
  type GridState
} from './glossary_data';
export interface GridAction {
  patches: GridPatch[];
  row: string;
  column: number;
  at: number;
  group?: string;
}
interface Attempt {
  operation_id: string;
  client_id: string;
  language: string;
  patches: GridPatch[];
  generation: number;
  rows: GridRow[];
}
interface Journal {
  key: string;
  base: GridRow[];
  rows: GridRow[];
  generation: number;
  savedGeneration: number;
  attempt?: Attempt;
  undo: GridAction[];
  redo: GridAction[];
}
const database = new Promise<IDBDatabase>((resolve, reject) => {
  const r = indexedDB.open(accountDatabase('kanava-glossary-tables'), 1);
  r.onupgradeneeded = () => r.result.createObjectStore('journals', {keyPath: 'key'});
  r.onsuccess = () => resolve(r.result);
  r.onerror = () => reject(r.error);
});
async function journal(key: string, value?: Journal | null): Promise<Journal | null> {
  const db = await database;
  return new Promise((resolve, reject) => {
    const tx = db.transaction('journals', value === undefined ? 'readonly' : 'readwrite'),
      store = tx.objectStore('journals');
    let result: Journal | null = null;
    const r = store.get(key);
    r.onsuccess = () => {
      result = r.result ?? null;
      if (value) store.put(value);
      else if (value === null) store.delete(key);
    };
    tx.oncomplete = () => resolve(result);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}
export class GlossarySession {
  rows: GridRow[] = [];
  base: GridRow[] = [];
  state!: GridState;
  error: unknown = null;
  undo: GridAction[] = [];
  redo: GridAction[] = [];
  changed = () => {};
  composing = false;
  private waiters: (() => void)[] = [];
  private generation = 0;
  private savedGeneration = 0;
  private attempt?: Attempt;
  private flight?: Promise<void>;
  private timer = 0;
  private writing = Promise.resolve();
  readonly key: string;
  constructor(
    readonly policyId: string,
    library: string,
    readonly language: string,
    readonly sharedProject?: string
  ) {
    this.key = `${library}:${clientId}:${policyId}`;
  }
  /** A shared project's table names that project: an owned project may use the same policy ID. */
  private get path() {
    return (
      `/policies/${this.policyId}/table` +
      (this.sharedProject ? `?project_id=${encodeURIComponent(this.sharedProject)}` : '')
    );
  }
  get pending() {
    return this.composing || !!this.attempt || !!this.flight || this.generation !== this.savedGeneration;
  }
  get status() {
    return this.error instanceof ApiError && this.error.status === 409
      ? 'Changed elsewhere · local edits retained'
      : this.error
        ? 'Save failed · keep this table open'
        : this.pending
          ? 'Saving…'
          : 'All changes saved';
  }
  async load() {
    this.state = await api<GridState>(this.path);
    this.rows = structuredClone(this.state.rows);
    this.base = structuredClone(this.state.rows);
    let local = await journal(this.key);
    if (
      local &&
      !local.attempt &&
      local.generation === local.savedGeneration &&
      JSON.stringify(local.rows) !== JSON.stringify(this.state.rows)
    )
      local = null;
    if (local) {
      Object.assign(this, {
        base: local.base,
        rows: local.rows,
        generation: local.generation,
        savedGeneration: local.savedGeneration,
        attempt: local.attempt,
        undo: local.undo,
        redo: local.redo
      });
      if (this.pending) void this.flush().catch(() => {});
    }
    this.changed();
  }
  private retain() {
    const value: Journal = {
      key: this.key,
      base: this.base,
      rows: this.rows,
      generation: this.generation,
      savedGeneration: this.savedGeneration,
      attempt: this.attempt,
      undo: this.undo,
      redo: this.redo
    };
    const copy = structuredClone(value);
    this.writing = this.writing
      .catch(() => {})
      .then(async () => {
        await journal(this.key, copy);
      });
    return this.writing;
  }
  commit(patches: GridPatch[], row: string, column: number, group?: string) {
    if (!patches.length) return;
    const last = this.undo.at(-1),
      at = Date.now();
    if (
      group &&
      last?.group === group &&
      !this.redo.length &&
      at - last.at < 800 &&
      patches.length === 1 &&
      last.patches.length === 1
    ) {
      last.patches[0].after = patches[0].after;
      last.at = at;
    } else this.undo.push({patches: structuredClone(patches), row, column, at, group});
    if (this.undo.length > 100) this.undo.shift();
    this.redo = [];
    this.rows = overlayChanges(this.rows, patches);
    this.edited();
  }
  private edited() {
    this.generation++;
    this.error = null;
    void this.retain().catch(e => {
      this.error = e;
      this.changed();
    });
    this.changed();
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.flush().catch(() => {}), 650);
  }
  travel(redo = false) {
    if (this.composing) return null;
    const from = redo ? this.redo : this.undo,
      action = from.at(-1);
    if (!action) return null;
    const patches = redo
      ? action.patches
      : action.patches.map(p => ({...p, before: p.after, after: p.before}));
    const rows = new Map(this.rows.map(row => [row.entry_id, row.cells]));
    for (const patch of patches) {
      const current = rows.get(patch.entry_id);
      const safe =
        patch.before === null
          ? !current
          : patch.after === null
            ? equalCells(current, patch.before)
            : !!current && patch.before.every((v, i) => v === patch.after![i] || current[i] === v);
      if (!safe)
        throw new Error(
          'Undo conflicts with saved changes. Local edits retained. Edit the cells or compare revisions.'
        );
    }
    from.pop();
    (redo ? this.undo : this.redo).push(action);
    delete action.group;
    this.rows = overlayChanges(this.rows, patches);
    this.edited();
    return action;
  }
  endComposition() {
    this.composing = false;
    this.waiters.splice(0).forEach(done => done());
  }
  async flush(): Promise<void> {
    clearTimeout(this.timer);
    if (this.composing) await new Promise<void>(resolve => this.waiters.push(resolve));
    if (this.flight) {
      await this.flight;
      if (this.pending) await this.flush();
      return;
    }
    if (!this.attempt && this.generation === this.savedGeneration) return;
    this.flight = (async () => {
      try {
        while (this.attempt || this.generation !== this.savedGeneration) {
          this.attempt ??= {
            operation_id: operation(),
            client_id: clientId,
            language: this.language,
            patches: gridDiff(this.base, this.rows),
            generation: this.generation,
            rows: structuredClone(this.rows)
          };
          const sent = this.attempt;
          await this.retain();
          const {generation: _generation, rows: _rows, ...body} = sent;
          const result = await api<GridState>(this.path, 'PATCH', body, sent.operation_id);
          const later = gridDiff(sent.rows, this.rows);
          this.state = result;
          this.base = structuredClone(result.rows);
          this.rows = overlayChanges(result.rows, later);
          this.savedGeneration = sent.generation;
          // Preserve the base actually edited, rather than silently accepting new same-cell values.
          this.attempt = later.length
            ? {
                operation_id: operation(),
                client_id: clientId,
                language: this.language,
                patches: later,
                generation: this.generation,
                rows: structuredClone(this.rows)
              }
            : undefined;
          this.error = null;
          await this.retain();
          this.changed();
        }
      } catch (error) {
        this.error = error;
        if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 409)
          this.attempt = undefined;
        await this.retain();
        throw error;
      }
    })();
    try {
      await this.flight;
    } finally {
      this.flight = undefined;
      this.changed();
    }
  }
  async comparison() {
    if (this.flight) await this.flight.catch(() => {});
    const saved = await api<GridState>(this.path);
    return {saved, patches: gridDiff(this.base, this.rows)};
  }
  async resolve(saved: GridState, keepLocal: boolean) {
    const patches = gridDiff(this.base, this.rows);
    this.state = saved;
    this.base = structuredClone(saved.rows);
    this.rows = keepLocal ? overlayChanges(saved.rows, patches) : structuredClone(saved.rows);
    this.attempt = undefined;
    this.undo = [];
    this.redo = [];
    this.error = null;
    this.edited();
    await this.flush();
  }
  dispose() {
    clearTimeout(this.timer);
    this.changed = () => {};
  }
}
