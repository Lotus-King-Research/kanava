import {recoveryStorage, accountDatabase} from './account';
import {policyBackground, backgroundSummaries, backgroundJournal} from './policy_background';
import {api, ApiError, clientId, operation} from './client';
import type {Policy} from './types';
import {
  emptyPolicyHistory,
  mergedPolicyPatches,
  recordPolicy,
  drainPolicyEntries,
  indexPolicyEntries,
  type PolicyHistory
} from './policy_history';

export interface PolicyDraft {
  draft_id: string;
  client_id: string;
  project_id: string;
  translation_edition_id: string;
  sequence: number;
  state: 'active' | 'applied' | 'discarded';
  policy: Policy;
  updated_at: string;
}
type SaveBody = {
  client_id: string;
  project_id: string;
  translation_edition_id: string;
  expected_sequence: number;
  policy: Policy;
};
export interface PolicyJournal {
  key: string;
  library: string;
  draft_id: string;
  client_id: string;
  project_id: string;
  translation_edition_id: string;
  sequence: number;
  policy: Policy;
  generation: number;
  savedGeneration: number;
  updated_at: string;
  history?: PolicyHistory;
  background?: boolean;
  pendingSave?: {id: string; generation: number; body?: SaveBody};
  pendingApply?: {id: string; sequence: number; generation: number};
  legacyApply?: {identity: string; payload: string};
}
export interface PolicyDraftSummary {
  id: string;
  client_id: string;
  policy_id: string;
  name: string;
  base_revision: number;
  entry_count: number;
  version: number;
  updated_at: string;
}
export interface PolicyMergePreview {
  preview_id: string;
  draft_sequence: number;
  current_revision: number;
  candidate: Policy;
  entry_order: string[];
  conflicts: {conflict_id: string; path: string[]; base: unknown; local: unknown; current: unknown}[];
}
const sessions = new Map<string, PolicyDraftSession>();
const compositions = new Map<HTMLElement, {done: Promise<void>; finish: () => void}>();
export function beginPolicyComposition(node: HTMLElement) {
  if (compositions.has(node)) return;
  let finish!: () => void;
  const done = new Promise<void>(resolve => {
    finish = resolve;
  });
  compositions.set(node, {done, finish});
}
export function endPolicyComposition(node: HTMLElement) {
  compositions.get(node)?.finish();
  compositions.delete(node);
}
const database = new Promise<IDBDatabase>((resolve, reject) => {
  const request = indexedDB.open(accountDatabase('kanava-policy-drafts'));
  request.onupgradeneeded = () => {
    if (!request.result.objectStoreNames.contains('journals'))
      request.result.createObjectStore('journals', {keyPath: 'key'});
  };
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});
// A separate store lets existing windows keep their v1 draft connection open.
// Adding undo must not block recovery behind an IndexedDB version upgrade.
const historyDatabase = new Promise<IDBDatabase>((resolve, reject) => {
  const request = indexedDB.open(accountDatabase('kanava-policy-history'), 1);
  request.onupgradeneeded = () => request.result.createObjectStore('histories', {keyPath: 'key'});
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});
async function write(value: PolicyJournal | string) {
  const db = await database;
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction('journals', 'readwrite');
    const store = tx.objectStore('journals');
    if (typeof value === 'string') store.delete(value);
    else store.put(value);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}
export async function policyJournals(library: string): Promise<PolicyJournal[]> {
  const db = await database;
  return new Promise((resolve, reject) => {
    const request = db.transaction('journals').objectStore('journals').getAll();
    request.onsuccess = () => resolve(request.result.filter((j: PolicyJournal) => j.library === library));
    request.onerror = () => reject(request.error);
  });
}
export async function savedPolicyHistory(library: string, policy: Policy): Promise<PolicyHistory> {
  const db = await historyDatabase;
  return new Promise((resolve, reject) => {
    const request = db
      .transaction('histories')
      .objectStore('histories')
      .get(`${library}:${clientId}:${policy.policy_id}`);
    request.onsuccess = () =>
      resolve(request.result?.revision === policy.revision ? request.result.history : emptyPolicyHistory());
    request.onerror = () => reject(request.error);
  });
}
async function retainAppliedHistory(library: string, policy: Policy, history: PolicyHistory) {
  history = structuredClone(history);
  for (const actions of [history.undo, history.redo]) for (const action of actions) delete action.group;
  history.undo = history.undo.filter(
    action => !action.patches.some(p => p.path[0] === 'scope' || p.path[0] === 'scope_id')
  );
  history.redo = history.redo.filter(
    action => !action.patches.some(p => p.path[0] === 'scope' || p.path[0] === 'scope_id')
  );
  const db = await historyDatabase;
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction('histories', 'readwrite');
    const store = tx.objectStore('histories'),
      key = `${library}:${clientId}:${policy.policy_id}`;
    const previous = store.get(key);
    previous.onsuccess = () => {
      if (!previous.result || previous.result.revision <= policy.revision)
        store.put({key, revision: policy.revision, history});
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}
export const retainPolicyJournal = (journal: PolicyJournal) => write(journal);
export function policyContent(policy: Policy): Policy {
  return {
    policy_id: policy.policy_id,
    name: policy.name,
    scope: policy.scope,
    scope_id: policy.scope_id,
    revision: policy.revision,
    entries: policy.entries,
    guidelines: policy.guidelines,
    active: policy.active,
    ...(policy.selected_only ? {selected_only: true} : {})
  };
}
export function policyComposing() {
  return compositions.size > 0;
}
export function pendingPolicies() {
  return compositions.size > 0 || [...sessions.values()].some(s => s.pending);
}
export async function flushPolicies() {
  await Promise.all([...compositions.values()].map(c => c.done));
  await Promise.all([...sessions.values()].map(s => s.flush()));
}
export class PolicyDraftSession {
  journal: PolicyJournal;
  private flight: Promise<void> | null = null;
  private writing: Promise<void> = Promise.resolve();
  private timer?: number;
  private closed = false;
  private backgroundPolicy: Policy | null = null;
  private backgroundHistory: PolicyHistory | undefined;
  private backgroundKey = '';
  private preparing: Promise<unknown> = Promise.resolve();
  error: unknown = null;
  onStatus: (() => void) | null = null;
  constructor(
    library: string,
    project: string,
    edition: string,
    policy: Policy,
    retained?: PolicyJournal,
    adopt = false
  ) {
    const id = retained?.draft_id ?? 'policy_draft_' + operation();
    this.journal = retained
      ? structuredClone(retained)
      : {
          key: `${library}:${id}`,
          library,
          draft_id: id,
          client_id: clientId,
          project_id: project,
          translation_edition_id: edition,
          sequence: 0,
          policy: adopt ? policy : structuredClone(policyContent(policy)),
          generation: 0,
          savedGeneration: 0,
          updated_at: new Date().toISOString()
        };
    sessions.set(this.journal.key, this);
    indexPolicyEntries(this.policy);
    if (this.policy.entries.length > 2000 || this.journal.background) this.prepareBackground();
  }
  static existing(journal: PolicyJournal) {
    return sessions.get(journal.key);
  }
  get policy() {
    return this.journal.policy;
  }
  get pending() {
    return (
      !this.closed && (!!this.journal.pendingSave || this.journal.generation !== this.journal.savedGeneration)
    );
  }
  /** A save sent before a reload, whose answer this window never had. */
  private get unconfirmed() {
    return !this.closed && !this.flight && !!this.journal.pendingSave;
  }
  /** The draft changed elsewhere since this window last saved or applied it. */
  get conflicted() {
    return this.error instanceof ApiError && this.error.code === 'REVISION_CONFLICT';
  }
  /** A save worth trying again: one that failed, or one a reload left unconfirmed; a conflict is compared instead. */
  get retryable() {
    return this.pending && !this.conflicted && (!!this.error || this.unconfirmed);
  }
  get status() {
    if (this.journal.legacyApply) return 'An earlier apply is unconfirmed · apply again to finish it.';
    if (this.error instanceof ApiError && this.error.code === 'REVISION_CONFLICT')
      return 'Changed elsewhere. Compare the local draft with the saved version.';
    if (this.error instanceof ApiError && this.error.code === 'SCHEMA_INVALID' && this.journal.sequence)
      return 'Draft saved · complete required fields before applying.';
    if (this.error) return 'Draft save failed · retry before leaving this browser.';
    if (this.unconfirmed) return 'Draft save not confirmed · retry before leaving this browser.';
    if (this.pending) return 'Saving…';
    return this.journal.sequence
      ? 'Changes saved · apply them to use them in translation.'
      : 'Changes not saved yet.';
  }
  private prepareBackground() {
    this.journal.background = true;
    this.backgroundPolicy = this.policy;
    this.backgroundKey = this.journal.key;
    this.backgroundHistory = this.journal.history;
    this.preparing = policyBackground('seed', this.journal.key, {journal: this.journal, durable: false});
    // A seed contains the current entries; earlier deltas must not be reapplied.
    drainPolicyEntries(this.policy);
  }
  private persist() {
    if (this.journal.background || this.policy.entries.length > 2000) {
      if (this.backgroundPolicy !== this.policy || this.backgroundKey !== this.journal.key)
        this.prepareBackground();
      const {policy, history, pendingSave, ...meta} = this.journal;
      const {entries: _entries, ...fields} = policy;
      const update = {
        meta,
        policy: fields,
        changes: drainPolicyEntries(policy),
        pendingSave: pendingSave ? {id: pendingSave.id, generation: pendingSave.generation} : undefined,
        history: {
          replace: history !== this.backgroundHistory ? history : undefined,
          undo: history?.undo.length ?? 0,
          redo: history?.redo.length ?? 0,
          lastUndo: history?.undo.at(-1),
          lastRedo: history?.redo.at(-1),
          focus: history?.focus
        }
      };
      // postMessage copies only the changed entries and the top undo actions.
      // Make the payload immutable now, before subsequent input can change it.
      const copy = structuredClone(update),
        key = this.journal.key;
      this.backgroundHistory = history;
      this.writing = this.writing
        .catch(() => {})
        .then(() => this.preparing)
        .then(() => policyBackground<void>('update', key, {update: copy}))
        .then(() => write(key));
    } else {
      const copy = structuredClone(this.journal);
      this.writing = this.writing.catch(() => {}).then(() => write(copy));
    }
    return this.writing;
  }
  changed() {
    if (this.closed) throw new Error('This draft has already been applied or discarded.');
    this.journal.generation++;
    this.journal.updated_at = new Date().toISOString();
    this.error = null;
    this.onStatus?.();
    void this.persist().catch(error => {
      this.error = error;
      this.onStatus?.();
    });
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.flush().catch(() => {}), 500);
  }
  async flush(): Promise<void> {
    clearTimeout(this.timer);
    await Promise.all([...compositions.values()].map(c => c.done));
    if (this.closed) return;
    if (this.journal.legacyApply) {
      await this.persist();
      return;
    }
    if (this.flight) {
      await this.flight;
      if (this.pending) await this.flush();
      return;
    }
    if (!this.pending) return;
    if (this.journal.pendingApply) await this.reconcileApplied();
    this.flight = (async () => {
      try {
        if (this.journal.background) {
          await this.persist();
          this.journal.pendingSave ??= await policyBackground<{id: string; generation: number}>(
            'prepare',
            this.journal.key,
            {operation: operation()}
          );
        } else if (!this.journal.pendingSave)
          this.journal.pendingSave = {
            id: operation(),
            generation: this.journal.generation,
            body: {
              client_id: this.journal.client_id,
              project_id: this.journal.project_id,
              translation_edition_id: this.journal.translation_edition_id,
              expected_sequence: this.journal.sequence,
              policy: structuredClone(policyContent(this.policy))
            }
          };
        const pending = this.journal.pendingSave!;
        await this.persist();
        const saved = this.journal.background
          ? await policyBackground<{sequence: number}>('send', this.journal.key)
          : await api<PolicyDraft>(
              `/policy-drafts/${this.journal.draft_id}`,
              'PUT',
              pending.body,
              pending.id
            );
        this.journal.sequence = saved.sequence;
        this.journal.savedGeneration = pending.generation;
        delete this.journal.pendingSave;
        this.error = null;
        await this.persist();
      } catch (error) {
        this.error = error;
        throw error;
      } finally {
        this.onStatus?.();
      }
    })();
    try {
      await this.flight;
    } finally {
      this.flight = null;
    }
    if (this.pending) await this.flush();
  }
  async apply(): Promise<Policy> {
    if (this.journal.legacyApply) {
      const legacy = this.journal.legacyApply;
      const result = await api<{policy: Policy}>(
        `/policies/${this.policy.policy_id}`,
        'PUT',
        JSON.parse(legacy.payload),
        legacy.identity
      );
      const attempted = JSON.parse(legacy.payload);
      const expected = policyContent({
        ...attempted,
        policy_id: this.policy.policy_id,
        revision: attempted.expected_revision
      });
      if (JSON.stringify(policyContent(this.policy)) !== JSON.stringify(expected)) {
        delete this.journal.legacyApply;
        await this.continueFromApplied(result.policy);
        return this.apply();
      }
      await retainAppliedHistory(
        this.journal.library,
        result.policy,
        this.journal.history ?? emptyPolicyHistory()
      );
      await this.close();
      return result.policy;
    }
    await this.flush();
    if (!this.journal.sequence) {
      this.changed();
      await this.flush();
    }
    this.journal.pendingApply ??= {
      id: operation(),
      sequence: this.journal.sequence,
      generation: this.journal.generation
    };
    await this.persist();
    const result = await this.reconcileApplied();
    if (this.pending) return this.apply();
    await retainAppliedHistory(this.journal.library, result, this.journal.history ?? emptyPolicyHistory());
    await this.close();
    return result;
  }
  private async reconcileApplied(): Promise<Policy> {
    const attempt = this.journal.pendingApply!;
    try {
      const result = await api<{policy: Policy}>(
        `/policy-drafts/${this.journal.draft_id}/apply`,
        'POST',
        {client_id: clientId, expected_sequence: attempt.sequence},
        attempt.id
      );
      if (this.journal.generation !== attempt.generation) {
        await this.continueFromApplied(result.policy);
      }
      return result.policy;
    } catch (error) {
      if (error instanceof ApiError && error.status < 500) {
        delete this.journal.pendingApply;
        await this.persist();
      }
      this.error = error;
      this.onStatus?.();
      throw error;
    }
  }
  private async continueFromApplied(policy: Policy) {
    const oldKey = this.journal.key;
    this.journal.draft_id = 'policy_draft_' + operation();
    this.journal.key = `${this.journal.library}:${this.journal.draft_id}`;
    this.policy.revision = policy.revision;
    this.journal.sequence = 0;
    this.journal.generation = 1;
    this.journal.savedGeneration = 0;
    delete this.journal.pendingApply;
    delete this.journal.pendingSave;
    await this.persist();
    await write(oldKey);
    await policyBackground('delete', oldKey);
    sessions.delete(oldKey);
    sessions.set(this.journal.key, this);
    this.onStatus?.();
  }
  async discard() {
    await this.flush();
    if (this.journal.sequence)
      await api(`/policy-drafts/${this.journal.draft_id}/discard`, 'POST', {
        client_id: clientId,
        expected_sequence: this.journal.sequence
      });
    await this.close();
  }
  async compare() {
    await this.flush();
    return api<PolicyMergePreview>(`/policy-drafts/${this.journal.draft_id}/compare`, 'POST', {
      client_id: clientId,
      expected_sequence: this.journal.sequence
    });
  }
  async merge(preview: PolicyMergePreview, choices: Record<string, string>) {
    await this.flush();
    const saved = await api<PolicyDraft>(`/policy-drafts/${this.journal.draft_id}/merge`, 'POST', {
      client_id: clientId,
      expected_sequence: this.journal.sequence,
      preview_id: preview.preview_id,
      choices
    });
    const patches = mergedPolicyPatches(this.policy, saved.policy);
    const path = patches[0]?.path;
    const focus = path
      ? {path: path[0] === 'entries' && path.length === 2 ? [...path, 'headword'] : path}
      : undefined;
    recordPolicy((this.journal.history ??= emptyPolicyHistory()), {
      label: 'Combine changes',
      patches,
      beforeFocus: focus,
      afterFocus: focus,
      at: Date.now()
    });
    this.journal.policy = saved.policy;
    this.journal.sequence = saved.sequence;
    this.journal.savedGeneration = this.journal.generation;
    delete this.journal.pendingApply;
    this.error = null;
    await this.persist();
    return saved.policy;
  }
  suspend() {
    this.closed = true;
    clearTimeout(this.timer);
    sessions.delete(this.journal.key);
  }
  async retain() {
    await this.persist();
  }
  private async close() {
    this.closed = true;
    clearTimeout(this.timer);
    await this.writing.catch(() => {});
    await write(this.journal.key);
    await policyBackground('delete', this.journal.key);
    sessions.delete(this.journal.key);
    try {
      recoveryStorage.removeItem(
        `kanava-policy-draft:${this.journal.library}:${this.journal.client_id}:${this.policy.policy_id}`
      );
      recoveryStorage.removeItem(
        `kanava-policy-draft:${this.journal.library}:${this.journal.client_id}:${this.policy.policy_id}:operation`
      );
    } catch {
      /* The acknowledged library state remains authoritative. */
    }
  }
}

export async function findBackgroundPolicyJournal(
  library: string,
  client: string,
  policyId: string,
  draftId?: string
) {
  let before = '',
    selected: {key: string; updated_at: string} | undefined;
  do {
    const page = await backgroundSummaries(library, before);
    for (const item of page.items)
      if (
        item.client_id === client &&
        item.policy.policy_id === policyId &&
        (!draftId || item.draft_id === draftId)
      ) {
        if (!selected || selected.updated_at < item.updated_at) selected = item;
      }
    if (selected && draftId) break;
    before = page.next ?? '';
  } while (before);
  return selected ? backgroundJournal(selected.key) : undefined;
}
