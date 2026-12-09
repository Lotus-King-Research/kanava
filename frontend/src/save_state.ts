/** One save state for the whole window, shown in the bar (H2).
 *
 * Every surface that saves either reports a state here or wraps its saves with `track`, and the bar
 * shows the most important one: Offline, then Changed elsewhere, then Not saved, then Saving…, then
 * Saved. Undo and each surface's own recovery stay the safety net; this only says what is happening. */
export type SaveKind = 'saved' | 'saving' | 'failed' | 'conflict' | 'offline';
const rank: Record<SaveKind, number> = {saved: 0, saving: 1, failed: 2, conflict: 3, offline: 4};

export class SaveState {
  private readonly sources = new Set<() => SaveKind | null>();
  private readonly listeners = new Set<(kind: SaveKind) => void>();
  private flights = 0;
  private failure = false;
  private unreachable = false;
  private last: SaveKind = 'saved';
  private timer = 0;
  constructor() {
    for (const type of ['online', 'offline']) addEventListener(type, () => this.check());
  }
  /** A surface's own state, asked for whenever the bar checks. Returns a function that removes it. */
  register(source: () => SaveKind | null) {
    this.sources.add(source);
    this.check();
    return () => {
      this.sources.delete(source);
      this.check();
    };
  }
  /** One save: Saving… while it runs, Not saved if it fails, until a later save succeeds. */
  async track<T>(save: Promise<T>): Promise<T> {
    this.flights++;
    this.check();
    try {
      const result = await save;
      this.failure = false;
      return result;
    } catch (error) {
      this.failure = true;
      throw error;
    } finally {
      this.flights--;
      this.check();
    }
  }
  /** Whether the library answered the last request. Kanava's library is local, so this, not the network, is what Offline means. */
  reach(ok: boolean) {
    if (this.unreachable !== ok) return;
    this.unreachable = !ok;
    this.check();
  }
  get current(): SaveKind {
    if (!navigator.onLine || this.unreachable) return 'offline';
    let kind: SaveKind = this.failure ? 'failed' : this.flights ? 'saving' : 'saved';
    for (const source of this.sources) {
      const value = source();
      if (value && rank[value] > rank[kind]) kind = value;
    }
    return kind;
  }
  /** The state listeners were last told, brought up to date first. A control drawn anew shows this, not `current`:
   * a state read past `check` would never be corrected if it cleared before the next check saw it (a bar redrawn
   * while a save ran stayed on Saving…). */
  get shown(): SaveKind {
    this.check();
    return this.last;
  }
  /** Called now with the state shown, then with each change of state. */
  subscribe(listener: (kind: SaveKind) => void) {
    const kind = this.shown;
    this.listeners.add(listener);
    listener(kind);
    return () => this.listeners.delete(listener);
  }
  /** Checks the sources now; surfaces call it after a change, and the bar also checks on a slow timer. */
  check() {
    const kind = this.current;
    if (kind === this.last) return;
    this.last = kind;
    for (const listener of this.listeners) listener(kind);
  }
  start() {
    clearInterval(this.timer);
    this.timer = window.setInterval(() => this.check(), 400);
  }
}

export const saveState = new SaveState();

/** What the bar says for each state, and what it offers. */
export const saveLabels: Record<SaveKind, {text: string; detail: string}> = {
  saved: {text: 'Saved', detail: 'Saved to the library.'},
  saving: {text: 'Saving…', detail: 'Saving to the library.'},
  failed: {text: 'Not saved', detail: 'Select to retry the save or open the affected passage.'},
  conflict: {
    text: 'Changed elsewhere',
    detail: 'Passage changed in another window. Select to compare drafts.'
  },
  offline: {text: 'Offline', detail: 'Library connection unavailable.'}
};
