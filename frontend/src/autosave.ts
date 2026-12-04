import {recoveryStorage} from './account';
import {ApiError, notify, operation, report} from './client';
import {saveState} from './save_state';

/** Saves a form's edits on their own (H2): a pause in typing, a finished change, or closing the form
 * saves them. Saves never overlap, and the last edit always wins: a change made during a save is saved
 * after it. The bar's one save state shows Saving… and Saved, or Not saved when a save fails. */
export interface Autosave {
  /** Saves now if anything is waiting, and resolves when every save has finished. */
  flush(): Promise<void>;
  /** Marks the form changed by a control that fires no input event, such as a list row added or removed. */
  changed(now?: boolean): void;
  /** Closes the form: saves what is waiting, says so of a value that cannot be saved, then stops listening. */
  close(): Promise<void>;
  dispose(): void;
}
export function autosave(fields: readonly HTMLElement[], save: () => Promise<void>, options: {delay?: number; valid?: () => boolean; invalid?: string; within?: HTMLElement; edited?: () => void} = {}): Autosave {
  const delay = options.delay ?? 600;
  let timer = 0, dirty = false, flight: Promise<void> | null = null;
  const run = async (): Promise<void> => {
    clearTimeout(timer); timer = 0;
    if (flight) { await flight; return dirty ? run() : undefined; }
    if (!dirty) return;
    if (options.valid && !options.valid()) { saveState.check(); return; }
    dirty = false;
    flight = saveState.track(save()).catch(error => { dirty = true; throw error; }).finally(() => { flight = null; saveState.check(); });
    await flight;
    if (dirty) await run();
  };
  const changed = (now = false) => {
    dirty = true; clearTimeout(timer); options.edited?.();
    if (now) void run().catch(report); else timer = window.setTimeout(() => void run().catch(report), delay);
    saveState.check();
  };
  const listeners = new AbortController();
  for (const node of fields) {
    node.addEventListener('input', () => changed(), {signal: listeners.signal});
    // A checkbox, a select or a field left behind saves at once.
    node.addEventListener('change', () => changed(true), {signal: listeners.signal});
  }
  // While a save waits for a pause in typing the bar says Saving…; an edit that cannot be saved yet, such as an invalid value, is Not saved.
  const unregister = saveState.register(() => timer || flight ? 'saving' : dirty ? 'failed' : null);
  const close = () => {
    // Closing saves what is waiting; a value that cannot be saved is said so, not dropped silently.
    if (dirty && options.valid && !options.valid()) notify(`A change was not saved: ${options.invalid ?? 'its value is not valid.'}`, true);
    return run().finally(() => handle.dispose());
  };
  if (options.within) {
    const dialog = options.within.closest('dialog') ?? options.within;
    dialog.addEventListener('close', () => void close().catch(report), {signal: listeners.signal});
  }
  const handle: Autosave = {flush: run, changed, close, dispose: () => { clearTimeout(timer); listeners.abort(); unregister(); }};
  return handle;
}

/** A settings form saved as one request at a time, with its unsaved values kept in this browser (#120).
 * A request whose answer is lost is sent again, unchanged and with its operation, before anything newer: the library
 * applies it once, and the next save carries the version it returned. Values not yet saved outlive the window: reopening
 * the form restores each one the library still holds as it was before the edit, and names any changed elsewhere since. */
export interface FormSave<V> {
  /** Sends the form's values, after any request still waiting for its answer. */
  save(): Promise<void>;
  /** Keeps the form's values in this browser until they are saved: call it on every edit. */
  keep(): void;
  /** What an earlier window left unsaved, combined with the saved values the form shows now; null when nothing was left. */
  restore(): V | null;
}
export function formSave<V extends Record<string, unknown>, R, B = unknown>(key: string, form: {
  /** The form's values now. */
  values: () => V;
  /** The request saving these values, with the version they replace. */
  request: (values: V) => B;
  send: (request: B, operation: string) => Promise<R>;
  /** Shows a saved answer. An answer sent again may be older than one already shown. */
  saved: (result: R) => void;
  labels: Record<keyof V, string>;
  /** Whether the form's values can be saved; values that cannot are not kept. */
  valid?: () => boolean;
}): FormSave<V> {
  type Attempt = {values: V; request: B; operation: string};
  const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  let base = form.values(), attempt: Attempt | undefined;
  const keep = () => {
    try {
      // A value that cannot be saved is not kept either: closing the form says so instead.
      const values = form.valid && !form.valid() ? attempt?.values ?? base : form.values();
      if (attempt || !same(values, base)) recoveryStorage.setItem(key, JSON.stringify({base, values, attempt})); else recoveryStorage.removeItem(key);
    } catch { /* Without browser storage, unsaved values last while the window is open. */ }
  };
  return {keep,
    restore() {
      let left: {base: V; values: V; attempt?: Attempt} | null = null;
      try { left = JSON.parse(recoveryStorage.getItem(key) ?? 'null'); } catch { /* An unreadable copy restores nothing. */ }
      if (!left?.base || !left.values) return null;
      const saved = form.values(), values = {...saved}, restored: string[] = [], elsewhere: string[] = [];
      attempt = left.attempt;
      for (const name of Object.keys(saved) as (keyof V)[]) {
        const mine = left.values[name];
        if (!(name in left.values) || same(mine, saved[name]) || same(mine, left.base[name])) continue;
        // The library still holds what the edit replaced, or this browser's own request whose answer was lost.
        if (same(saved[name], left.base[name]) || attempt && same(saved[name], attempt.values[name])) {values[name] = mine; restored.push(form.labels[name]);}
        else elsewhere.push(form.labels[name]);
      }
      if (restored.length) notify(`Recovered unsaved changes: ${restored.join(', ')}.`);
      if (elsewhere.length) notify(`Changed in another window, so unsaved changes here were not recovered: ${elsewhere.join(', ')}.`, true);
      if (!restored.length && !attempt) {recoveryStorage.removeItem(key); return null;}
      return values;
    },
    async save() {
      for (;;) {
        const replay = !!attempt;
        if (!attempt) {const values = form.values(); attempt = {values, request: form.request(values), operation: operation()};}
        const sent = attempt; keep();
        try {
          const result = await form.send(sent.request, sent.operation);
          attempt = undefined; base = sent.values; form.saved(result); keep();
          if (!replay || same(form.values(), base)) return;
        } catch (error) {
          const refused = error instanceof ApiError && error.status >= 400 && error.status < 500;
          if (refused) attempt = undefined;
          keep();
          // A request sent again that the library refuses gives way to what the form holds now.
          if (!refused || !replay) throw error;
        }
      }
    },
  };
}
