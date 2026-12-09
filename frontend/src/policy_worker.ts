import {accountDatabase} from './account';
// Expensive collection cloning, durable checkpointing and HTTP serialization run
// here, never in a text-input handler. Small deltas are committed between full
// checkpoints; a crash can replay at most 64 retained deltas for a journal.
import type {PolicyJournal} from './policy_drafts';
import type {GlossaryEntry, Policy} from './types';
type Change = {id: string; index: number; entry: GlossaryEntry | null};
type Update = {
  meta: Omit<PolicyJournal, 'policy' | 'history' | 'pendingSave'>;
  policy: Omit<Policy, 'entries'>;
  changes: Change[];
  history: {
    replace?: PolicyJournal['history'];
    undo: number;
    redo: number;
    lastUndo?: unknown;
    lastRedo?: unknown;
    focus?: unknown;
  };
  pendingSave?: {id: string; generation: number};
};
const db = new Promise<IDBDatabase>((resolve, reject) => {
  const request = indexedDB.open(accountDatabase('kanava-policy-worker'), 1);
  request.onupgradeneeded = () => {
    const database = request.result;
    database.createObjectStore('bases', {keyPath: 'key'});
    database.createObjectStore('summaries', {keyPath: 'key'});
    database.createObjectStore('pending', {keyPath: 'key'});
    database.createObjectStore('deltas', {keyPath: ['key', 'sequence']});
  };
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});
const cache = new Map<
  string,
  {journal: PolicyJournal; sequence: number; durable: boolean; entries: Map<string, GlossaryEntry>}
>();
const queues = new Map<string, Promise<unknown>>();
const requestValue = <T>(request: IDBRequest<T>) =>
  new Promise<T>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
const complete = (tx: IDBTransaction) =>
  new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
const range = (key: string) => IDBKeyRange.bound([key, 0], [key, Number.MAX_SAFE_INTEGER]);
function summary(journal: PolicyJournal) {
  const {entries, ...policy} = journal.policy;
  return {
    key: journal.key,
    library: journal.library,
    client_id: journal.client_id,
    draft_id: journal.draft_id,
    project_id: journal.project_id,
    translation_edition_id: journal.translation_edition_id,
    generation: journal.generation,
    savedGeneration: journal.savedGeneration,
    updated_at: journal.updated_at,
    entry_count: entries.length,
    policy
  };
}
function apply(state: {journal: PolicyJournal; entries: Map<string, GlossaryEntry>}, update: Update) {
  const journal = state.journal;
  delete journal.pendingApply;
  delete journal.legacyApply;
  Object.assign(journal, update.meta);
  Object.assign(journal.policy, update.policy);
  for (const change of update.changes) {
    const existing = state.entries.get(change.id);
    if (existing && change.entry) Object.assign(existing, change.entry);
    else if (existing) {
      journal.policy.entries.splice(journal.policy.entries.indexOf(existing), 1);
      state.entries.delete(change.id);
    } else if (change.entry) {
      journal.policy.entries.splice(change.index, 0, change.entry);
      state.entries.set(change.id, change.entry);
    }
  }
  if (update.history.replace) journal.history = update.history.replace;
  const history = (journal.history ??= {undo: [], redo: []});
  history.undo.length = update.history.undo;
  history.redo.length = update.history.redo;
  if (update.history.lastUndo)
    history.undo[history.undo.length - 1] = update.history.lastUndo as (typeof history.undo)[number];
  if (update.history.lastRedo)
    history.redo[history.redo.length - 1] = update.history.lastRedo as (typeof history.redo)[number];
  history.focus = update.history.focus as typeof history.focus;
  if (update.pendingSave) journal.pendingSave = update.pendingSave as PolicyJournal['pendingSave'];
  else delete journal.pendingSave;
}
async function load(key: string) {
  const existing = cache.get(key);
  if (existing) return existing;
  const database = await db,
    tx = database.transaction(['bases', 'deltas']);
  const [base, deltas] = await Promise.all([
    requestValue(tx.objectStore('bases').get(key)),
    requestValue(tx.objectStore('deltas').getAll(range(key)))
  ]);
  if (!base) throw new Error('The unsaved changes were not found.');
  const state = {
    journal: base.journal as PolicyJournal,
    sequence: 0,
    durable: true,
    entries: new Map<string, GlossaryEntry>()
  };
  state.entries = new Map(state.journal.policy.entries.map(e => [e.entry_id, e]));
  for (const delta of deltas) {
    apply(state, delta.update);
    state.sequence = delta.sequence;
  }
  cache.set(key, state);
  return state;
}
async function checkpoint(key: string, update?: Update) {
  const state = await load(key);
  if (update) apply(state, update);
  const database = await db,
    tx = database.transaction(['bases', 'summaries', 'deltas'], 'readwrite');
  if (!state.durable || !update || state.sequence >= 64) {
    tx.objectStore('bases').put({key, journal: state.journal});
    tx.objectStore('deltas').delete(range(key));
    state.sequence = 0;
  } else tx.objectStore('deltas').put({key, sequence: ++state.sequence, update});
  tx.objectStore('summaries').put(summary(state.journal));
  try {
    await complete(tx);
    state.durable = true;
  } catch (error) {
    state.durable = false;
    throw error;
  }
}
// biome-ignore lint/suspicious/noExplicitAny: each command reads its own fields from the message.
async function execute(message: any): Promise<unknown> {
  const {key, command} = message;
  if (command === 'seed') {
    const journal = message.journal as PolicyJournal;
    if (journal.pendingSave?.body) {
      const database = await db,
        tx = database.transaction('pending', 'readwrite');
      tx.objectStore('pending').put({key, ...journal.pendingSave});
      await complete(tx);
      delete journal.pendingSave.body;
    }
    cache.set(key, {
      journal,
      sequence: 0,
      durable: false,
      entries: new Map(journal.policy.entries.map(e => [e.entry_id, e]))
    });
    if (message.durable) await checkpoint(key);
    return null;
  }
  if (command === 'update') {
    await checkpoint(key, message.update);
    return null;
  }
  if (command === 'get') return (await load(key)).journal;
  if (command === 'delete') {
    const database = await db,
      tx = database.transaction(['bases', 'summaries', 'deltas', 'pending'], 'readwrite');
    for (const name of ['bases', 'summaries', 'pending']) tx.objectStore(name).delete(key);
    tx.objectStore('deltas').delete(range(key));
    await complete(tx);
    cache.delete(key);
    return null;
  }
  if (command === 'prepare') {
    const state = await load(key),
      journal = state.journal;
    if (journal.pendingSave) return {id: journal.pendingSave.id, generation: journal.pendingSave.generation};
    const pending = {
      id: message.operation,
      generation: journal.generation,
      body: {
        client_id: journal.client_id,
        project_id: journal.project_id,
        translation_edition_id: journal.translation_edition_id,
        expected_sequence: journal.sequence,
        policy: structuredClone({
          policy_id: journal.policy.policy_id,
          name: journal.policy.name,
          scope: journal.policy.scope,
          scope_id: journal.policy.scope_id,
          revision: journal.policy.revision,
          entries: journal.policy.entries,
          guidelines: journal.policy.guidelines,
          active: journal.policy.active
        })
      }
    };
    const database = await db,
      tx = database.transaction('pending', 'readwrite');
    tx.objectStore('pending').put({key, ...pending});
    await complete(tx);
    journal.pendingSave = {id: pending.id, generation: pending.generation} as PolicyJournal['pendingSave'];
    await checkpoint(key);
    return journal.pendingSave;
  }
  if (command === 'list') {
    const database = await db,
      tx = database.transaction('summaries');
    const prefix = message.library + ':',
      before = message.before || '\uffff';
    const selected: unknown[] = [];
    await new Promise<void>((resolve, reject) => {
      const request = tx
        .objectStore('summaries')
        .openCursor(IDBKeyRange.bound(prefix, prefix + '\uffff'), 'prev');
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const cursor = request.result;
        if (!cursor || selected.length > message.limit) {
          resolve();
          return;
        }
        if (String(cursor.key) < before) selected.push(cursor.value);
        cursor.continue();
      };
    });
    return {
      items: selected.slice(0, message.limit),
      next: selected.length > message.limit ? (selected[message.limit - 1] as {key: string}).key : null
    };
  }
  throw new Error('Unknown glossary worker operation.');
}
async function send(key: string) {
  const database = await db,
    pending = await requestValue(database.transaction('pending').objectStore('pending').get(key));
  if (!pending) throw new Error('The change to send is missing; nothing was sent.');
  const journal = (await load(key)).journal;
  const response = await fetch('/api/policy-drafts/' + journal.draft_id, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
      'X-Kanava-Client': journal.client_id,
      'X-Operation-Id': pending.id
    },
    body: JSON.stringify(pending.body)
  });
  const value = await response.json();
  if (!response.ok)
    throw Object.assign(new Error(value.message), {
      code: value.code,
      status: response.status,
      diagnostics: value.diagnostics
    });
  return {sequence: value.sequence};
}
self.onmessage = (event: MessageEvent) => {
  const message = event.data;
  const work =
    message.command === 'send'
      ? send(message.key)
      : (queues.get(message.key) ?? Promise.resolve()).catch(() => {}).then(() => execute(message));
  if (message.command !== 'send') queues.set(message.key, work);
  void work.then(
    value => self.postMessage({id: message.id, value}),
    error =>
      self.postMessage({
        id: message.id,
        error: {
          message: error.message ?? String(error),
          code: error.code,
          status: error.status,
          diagnostics: error.diagnostics
        }
      })
  );
};
