import {notify, report} from './client';
import {saveState} from './save_state';

/** Saves a form's edits on their own (H2): a pause in typing, a finished change, or closing the form
 * saves them. Saves never overlap, and the last edit always wins: a change made during a save is saved
 * after it. The bar's one save state shows Saving… and Saved, or Not saved when a save fails. */
export interface Autosave {
  /** Saves now if anything is waiting, and resolves when every save has finished. */
  flush(): Promise<void>;
  /** Marks the form changed by a control that fires no input event, such as a list row added or removed. */
  changed(now?: boolean): void;
  dispose(): void;
}
export function autosave(fields: readonly HTMLElement[], save: () => Promise<void>, options: {delay?: number; valid?: () => boolean; invalid?: string; within?: HTMLElement} = {}): Autosave {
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
    dirty = true; clearTimeout(timer);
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
  if (options.within) {
    const dialog = options.within.closest('dialog') ?? options.within;
    dialog.addEventListener('close', () => {
      // Closing saves what is waiting; a value that cannot be saved is said so, not dropped silently.
      if (dirty && options.valid && !options.valid()) notify(`A change was not saved: ${options.invalid ?? 'its value is not valid.'}`, true);
      void run().catch(report).finally(() => handle.dispose());
    }, {signal: listeners.signal});
  }
  const handle: Autosave = {flush: run, changed, dispose: () => { clearTimeout(timer); listeners.abort(); unregister(); }};
  return handle;
}
