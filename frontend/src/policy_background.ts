import {hostedAccount} from './account';
import {ApiError} from './client';
import type {PolicyJournal} from './policy_drafts';
import type {Policy} from './types';
const worker = new Worker(new URL('./policy_worker.ts', import.meta.url), {
  type: 'module',
  name: hostedAccount
});
let next = 0;
const waiting = new Map<number, {resolve: (value: unknown) => void; reject: (error: unknown) => void}>();
worker.onmessage = event => {
  const {id, value, error} = event.data,
    item = waiting.get(id);
  if (!item) return;
  waiting.delete(id);
  if (error)
    item.reject(
      error.code
        ? new ApiError(error.code, error.message, error.status, error.diagnostics)
        : new Error(error.message)
    );
  else item.resolve(value);
};
worker.onerror = event => {
  for (const item of waiting.values())
    item.reject(new Error(event.message || 'Recovering unsaved glossary changes failed.'));
  waiting.clear();
};
export function policyBackground<T>(
  command: string,
  key: string,
  data: Record<string, unknown> = {}
): Promise<T> {
  return new Promise<unknown>((resolve, reject) => {
    const id = ++next;
    waiting.set(id, {resolve, reject});
    worker.postMessage({id, command, key, ...data});
  }) as Promise<T>;
}
export interface BackgroundSummary {
  key: string;
  library: string;
  client_id: string;
  draft_id: string;
  project_id: string;
  translation_edition_id: string;
  generation: number;
  savedGeneration: number;
  updated_at: string;
  entry_count: number;
  policy: Omit<Policy, 'entries'>;
}
export const backgroundSummaries = (library: string, before = '', limit = 30) =>
  policyBackground<{items: BackgroundSummary[]; next: string | null}>('list', 'list:' + library, {
    library,
    before,
    limit
  });
export const backgroundJournal = (key: string) => policyBackground<PolicyJournal>('get', key);
