import {api, button, details, el, operation} from './client';

/** One imported English edition: what it still needs before review, and the one action that accepts it unchanged.
 * Every rule (which passages qualify, what is committed, provenance) is the backend operation's; this only shows it. */
export interface ImportedFailure {
  segment_id: number;
  pair_id: string;
  code: string;
  message: string;
}
export interface ImportedStatus {
  edition_id: string;
  imported: boolean;
  total: number;
  accepted: number;
  accepted_unchanged: number;
  pending: number;
  failed: number;
  changed: number;
  empty: number;
  missing: number;
  words: number;
  phonetics: number;
  running: boolean;
  can_start: boolean;
  ready_possible: boolean;
  word_matching: boolean;
  package: {package_id: string; title: string; source_revision: string; package_sha256: string};
  failures: ImportedFailure[];
  changed_passages: {segment_id: number; pair_id: string}[];
  job: {
    job_id: string;
    state: string;
    current_stage: string | null;
    completed_segments: number;
    total_segments: number;
    failed_segments: number;
    error: {code: string; message: string} | null;
  } | null;
}

const stages: Record<string, string> = {
  tokenization: 'preparing words',
  phonetics: 'adding phonetics',
  alignment: 'aligning words',
  acceptance: 'accepting passages',
  preflight: 'starting'
};

export const importedStatus = (editionId: string) =>
  api<ImportedStatus>(`/editions/${encodeURIComponent(editionId)}/imported-acceptance`);

/** Imported editions among ``editionIds``, with their status. */
export async function importedEditions(editionIds: string[]) {
  const values = await Promise.all(editionIds.map(importedStatus));
  return values.filter(value => value.imported);
}

const plural = (n: number, one: string, many = one + 's') => `${n} ${n === 1 ? one : many}`;

export function importedPanel(status: ImportedStatus, refresh: () => Promise<void>) {
  const root = el('section', 'imported-english');
  root.setAttribute('aria-label', 'Imported English');
  root.dataset.edition = status.edition_id;
  // The package exactly as it was imported (#412): it inspects and imports again, here or in another library.
  const original = el('a', '', 'Download the imported package');
  original.href = `/api/completed-packages/${encodeURIComponent(status.package.package_id)}/export`;
  original.download = `${status.package.title}.json`;
  const named = el(
    'p',
    'muted',
    `${status.package.title} · source ${status.package.source_revision.slice(0, 12)} · `
  );
  named.append(original);
  root.append(el('h3', '', 'Imported English'), named);
  const parts = [`${status.accepted} of ${plural(status.total, 'passage')} accepted`];
  if (status.pending) parts.push(`${status.pending} waiting`);
  if (status.failed) parts.push(`${status.failed} need${status.failed === 1 ? 's' : ''} attention`);
  if (status.changed) parts.push(`${status.changed} changed after import`);
  if (status.empty) parts.push(`${status.empty} without English`);
  const summary = el('p', 'imported-summary', parts.join(' · '));
  summary.setAttribute('role', 'status');
  root.append(summary);
  const job = status.job,
    active = status.running && job && ['queued', 'running'].includes(job.state);
  if (active) {
    const stage = job.current_stage
      ? (stages[job.current_stage] ?? job.current_stage.replaceAll('_', ' '))
      : 'waiting';
    root.append(
      el(
        'p',
        'muted',
        `${job.state === 'queued' ? 'Waiting' : 'Running'} · ${stage}. Pause, resume or cancel it under Runs.`
      )
    );
  } else if (status.running && job) {
    root.append(
      el(
        'p',
        'muted',
        `The last run is ${job.state}${job.error ? `: ${job.error.message}` : ''}. Resume or cancel it under Runs.`
      )
    );
  }
  root.append(
    el(
      'p',
      'muted',
      status.word_matching
        ? 'Kanava links each passage’s English to its Tibetan words with the word-alignment model, then accepts the English exactly as imported. ' +
            'It never translates or edits the English, starts AI review, or marks a passage Ready.'
        : 'Word matching is off for this project, so Kanava accepts the English exactly as imported, without word links and without AI. ' +
            'It never translates or edits the English, starts AI review, or marks a passage Ready.'
    )
  );
  const actions = el('div', 'panel-actions');
  // Passages that failed in the last run wait too: a new run retries them.
  if (status.pending + status.failed && !status.running && status.can_start) {
    const verb = status.word_matching ? 'Align and accept' : 'Accept';
    const label = !status.pending
      ? 'Retry the passages that need attention'
      : status.accepted || status.failed
        ? `${verb} the remaining passages`
        : `${verb} imported English`;
    actions.append(
      button(
        label,
        async () => {
          const id = operation();
          await api(
            `/editions/${encodeURIComponent(status.edition_id)}/imported-acceptance`,
            'POST',
            {operation_id: id},
            id
          );
          await refresh();
        },
        'primary'
      )
    );
  }
  if (actions.childElementCount) root.append(actions);
  const lines: string[] = [
    ...status.failures.map(item => `Passage ${item.segment_id} (${item.pair_id}): ${item.message}`),
    ...status.changed_passages.map(
      item =>
        `Passage ${item.segment_id} (${item.pair_id}): changed after import, so it is left for the editor.`
    )
  ];
  if (lines.length) root.append(details(lines, 'Passages left as drafts'));
  return root;
}
