import {recoveryStorage} from './account';
import {ApiError, clientId, notify, operation, report} from './client';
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

/** A settings form saved as one request at a time, with its unsaved values kept in this window's own copy (#120, #221).
 * A request whose answer is lost is sent again, unchanged and with its operation, before anything newer: the library
 * applies it once, and the next save carries the version it returned. Values not yet saved outlive the window: reopening
 * the form sends such a request again first, so its outcome is known, then restores every unsaved value when nothing else
 * has changed since, or else each one whose saved value is still the one it replaced, and names the rest. */
export interface FormSave<V> {
  /** Sends the form's values, after any request still waiting for its answer. */
  save(): Promise<void>;
  /** Keeps the form's values in this window's copy until they are saved: call it on every edit. */
  keep(): void;
  /** What this window left unsaved, combined with the saved values the form shows now; null when nothing was left. */
  restore(): Promise<V | null>;
}
export function formSave<V extends Record<string, unknown>, R, B = unknown>(name: string, form: {
  /** The form's values now. */
  values: () => V;
  /** The version of the saved values that the form's values replace. */
  version: () => number;
  /** The request saving these values, with that version. */
  request: (values: V) => B;
  send: (request: B, operation: string) => Promise<R>;
  /** Shows a saved answer. An answer sent again may be older than one already shown. */
  saved: (result: R) => void;
  labels: Record<keyof V, string>;
  /** Whether the form's values can be saved; values that cannot are neither kept nor sent. */
  valid?: () => boolean;
}): FormSave<V> {
  type Attempt = {values: V; version: number; request: B; operation: string};
  type Left = {base: V; version?: number; values: V; attempt?: Attempt};
  const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  const refused = (error: unknown) => error instanceof ApiError && error.status >= 400 && error.status < 500;
  const key = `${name}:${clientId}`;
  // `base` is what the library last confirmed, at `version`.
  let base = form.values(), version = form.version(), attempt: Attempt | undefined;
  const keep = () => {
    try {
      // A value that cannot be saved is not kept either: closing the form says so instead.
      const values = form.valid && !form.valid() ? attempt?.values ?? base : form.values();
      if (attempt || !same(values, base)) recoveryStorage.setItem(key, JSON.stringify({base, version, values, attempt})); else recoveryStorage.removeItem(key);
    } catch { /* Without browser storage, unsaved values last while the window is open. */ }
  };
  return {keep,
    async restore() {
      let left: Left | null = null;
      try {
        left = JSON.parse(recoveryStorage.getItem(key) ?? 'null');
        // A copy kept under the form's shared name, before each window had its own, is taken up by the first window to open it.
        if (!left) {left = JSON.parse(recoveryStorage.getItem(name) ?? 'null'); if (left) {recoveryStorage.removeItem(name); recoveryStorage.setItem(key, JSON.stringify(left));}}
      } catch { /* An unreadable copy restores nothing. */ }
      if (!left?.base || !left.values) return null;
      let replaced = left.base, based = left.version;
      if (left.attempt) {
        try {
          form.saved(await form.send(left.attempt.request, left.attempt.operation));
          base = replaced = left.attempt.values; version = form.version(); based = left.attempt.version + 1;
        } catch (error) {
          // Its outcome stays unknown: the unsaved values are shown, and saved once the library answers.
          if (!refused(error)) {attempt = left.attempt; return left.values;}
        }
      }
      const saved = form.values(), values = {...saved}, restored: string[] = [], elsewhere: string[] = [];
      const unchanged = based !== undefined && based === form.version();
      for (const field of Object.keys(saved) as (keyof V)[]) {
        const mine = left.values[field];
        if (!(field in left.values) || same(mine, saved[field])) continue;
        // Changed only elsewhere: the saved value stays, unremarked.
        if (!unchanged && same(mine, replaced[field])) continue;
        if (unchanged || same(saved[field], replaced[field])) {values[field] = mine; restored.push(form.labels[field]);}
        else elsewhere.push(form.labels[field]);
      }
      if (restored.length) notify(`Recovered unsaved changes: ${restored.join(', ')}.`);
      if (elsewhere.length) notify(`Changed in another window, so unsaved changes here were not recovered: ${elsewhere.join(', ')}.`, true);
      if (!restored.length) {keep(); return null;}
      return values;
    },
    async save() {
      for (;;) {
        const replay = !!attempt;
        if (!attempt) {
          // Nothing new to send, or a value that cannot be saved, which autosave reports.
          if (form.valid && !form.valid() || same(form.values(), base)) return;
          const values = form.values(); attempt = {values, version: form.version(), request: form.request(values), operation: operation()};
        }
        const sent = attempt; keep();
        try {
          const result = await form.send(sent.request, sent.operation);
          attempt = undefined; form.saved(result); base = sent.values; version = form.version(); keep();
          if (!replay) return;
        } catch (error) {
          if (refused(error)) attempt = undefined;
          keep();
          // A request sent again that the library refuses gives way to what the form holds now.
          if (!refused(error) || !replay) throw error;
        }
      }
    },
  };
}
