import {actionBar, api, button, el, report} from './client';
import {timestamp} from './dates';
import {importedEditions, importedPanel} from './imported_acceptance';
import {passageLabel, runState} from './labels';
import {reason} from './processing_status';
import type {Job, ProcessingAttempt, RunDetail} from './types';
interface JobPage {
  items: Job[];
  total: number;
  next_before: number | null;
}
interface StepPage extends RunDetail {
  next_before: number | null;
}
/** What the project's model attempts used, as the providers reported it (GET /projects/{id}/token-usage). */
interface UsageTotals {
  items: number;
  coverage: Record<'reported' | 'partial' | 'unknown' | 'not_started', number>;
  tokens: Record<string, {reported_tokens: number; unknown_items: number}>;
}
interface Usage {
  totals: UsageTotals;
  by_operation: Record<string, UsageTotals>;
}

/** Run history, one line per run (H1): what ran, how it ended, and when. A run's steps open on demand.
 * The bar's status shows what is happening now; this is the record. */
const kinds: Record<string, string> = {
  pipeline: 'Translation run',
  review: 'Review',
  // Runs kept from when each word of a translation was linked to its Tibetan.
  alignment: 'Word links',
  research: 'Research',
  annotation: 'Note',
  passage_fix: 'Passage correction',
  final_edit: 'Final edit',
  signoff: 'Sign-off preparation',
  backfill: 'Passage check'
};
const stages: Record<string, string> = {
  preflight: 'starting',
  segmentation: 'dividing into passages',
  tokenization: 'preparing words',
  translation: 'translating',
  phonetics: 'adding phonetics',
  policy_checks: 'checking terms',
  ai_review: 'reviewing',
  awaiting_human_review: 'waiting for you',
  ai_review_retained: 'review kept',
  review_retry_wait: 'waiting to retry review automatically',
  stage_failures: 'some passages failed',
  alignment: 'linking words',
  alignment_proposed: 'word links suggested',
  alignment_superseded: 'word links replaced',
  word_matching_off: 'word links no longer made',
  acceptance: 'accepting passages',
  fix_translation: 'applying correction',
  fix_review: 'reviewing correction',
  fix_passed: 'passed AI review',
  fix_limit: 'round limit reached',
  fix_changes_requested: 'changes still requested',
  fix_uncertain: 'review uncertain',
  fix_unchanged: 'no correction applied',
  fix_stopped: 'stopped before overwriting a change',
  research: 'researching',
  research_complete: 'research ready',
  annotation: 'answering',
  annotation_complete: 'answered',
  translation_complete: 'translated',
  imported_accepted: 'imported English accepted',
  imported_drafts_remain: 'some passages left as drafts',
  imported_english_kept: 'imported English kept, nothing to translate',
  final_edit: 'editing Reader edition',
  final_edit_ready: 'suggestions waiting for you',
  final_edit_unchanged: 'no changes suggested',
  final_edit_held: 'complete · review notes retained',
  final_edit_superseded: 'reviewed text changed',
  signoff_preparation: 'preparing sign-off',
  signoff_prepared: 'findings assessed',
  signoff_superseded: 'reviewed text changed'
};
const operations: Record<string, string> = {
  tokenization: 'Preparing words',
  translation: 'Translating',
  phonetics: 'Adding phonetics',
  policy_checks: 'Checking terms',
  review: 'Reviewing',
  ai_review: 'Reviewing',
  alignment: 'Linking words',
  research: 'Researching',
  annotation: 'Answering',
  segmentation: 'Dividing into passages',
  preflight: 'Starting',
  final_edit: 'Editing Reader edition'
};
const stepStates: Record<string, string> = {
  running: 'running',
  completed: 'done',
  failed: 'failed',
  interrupted: 'stopped'
};
const label = (value: string | undefined, map: Record<string, string>) =>
  value ? (map[value] ?? value.replaceAll('_', ' ')) : '';
const transportFailures: Record<string, string> = {
  websocket_idle_timeout: 'WebSocket stopped sending events',
  websocket_send_timeout: 'WebSocket send timed out',
  http_stream_idle_timeout: 'HTTP stream stopped sending events',
  stream_disconnected: 'provider stream disconnected'
};

const number = new Intl.NumberFormat();
const tokens = (totals: UsageTotals) =>
  (totals.tokens.input_tokens?.reported_tokens ?? 0) + (totals.tokens.output_tokens?.reported_tokens ?? 0);
/** A total is a floor while some attempts did not report all they used. */
const floor = (totals: UsageTotals) =>
  totals.coverage.partial || totals.coverage.unknown ? 'at least ' : '';
const attempts = (value: number) => `${number.format(value)} model ${value === 1 ? 'attempt' : 'attempts'}`;

/** The tokens the project's work used, with the runs that used them (weak spots E5): one line, open for the input and
 * output, how many attempts reported their use, and each operation's share. */
export function usageSummary(usage: Usage) {
  const totals = usage.totals,
    box = el('details', 'processing-usage');
  box.append(
    el(
      'summary',
      '',
      totals.items ? `Tokens · ${floor(totals)}${number.format(tokens(totals))}` : 'Tokens · none used yet'
    )
  );
  if (!totals.items) return box;
  const {reported, partial, unknown, not_started: unstarted} = totals.coverage;
  box.append(
    el(
      'p',
      '',
      `${number.format(totals.tokens.input_tokens?.reported_tokens ?? 0)} input · ${number.format(totals.tokens.output_tokens?.reported_tokens ?? 0)} output`
    ),
    el(
      'p',
      'muted',
      `From ${attempts(totals.items)}: ${number.format(reported)} reported their tokens${partial ? `, ${number.format(partial)} only in part` : ''}` +
        `${unknown ? `, ${number.format(unknown)} did not` : ''}${unstarted ? `, ${number.format(unstarted)} never started` : ''}.`
    )
  );
  const shares = Object.entries(usage.by_operation);
  if (shares.length) {
    const list = el('ul', 'processing-usage-operations');
    for (const [operation, share] of shares)
      list.append(
        el(
          'li',
          '',
          `${label(operation, operations)} · ${floor(share)}${number.format(tokens(share))} tokens · ${attempts(share.items)}`
        )
      );
    box.append(list);
  }
  return box;
}

function attemptDetail(attempt: ProcessingAttempt) {
  const provider =
    attempt.transport === 'cli'
      ? 'Codex'
      : attempt.transport === 'claude'
        ? 'Claude'
        : ['gemini', 'antigravity'].includes(attempt.transport ?? '')
          ? 'Gemini'
          : 'AI';
  const details = [`${provider} attempt ${attempt.status}`];
  const seconds = (ms: number) => `${(ms / 1000).toFixed(1)}s`;
  if (attempt.capacity_wait_ms != null)
    details.push(`waited ${seconds(attempt.capacity_wait_ms)} for capacity`);
  if (attempt.process_ms != null) details.push(`ran ${seconds(attempt.process_ms)}`);
  if (attempt.recovery_seconds) details.push(`allowed ${attempt.recovery_seconds}s for reconnecting`);
  if (attempt.completed_output_items?.reasoning) details.push('reasoning item received');
  if (attempt.completed_output_items?.message) details.push('message item received');
  const failure = attempt.inference_events?.filter(event => event.failure).at(-1);
  if (failure?.failure && transportFailures[failure.failure])
    details.push(transportFailures[failure.failure]);
  const last = attempt.inference_events?.at(-1);
  if (last)
    details.push(
      last.kind === 'inference_started' ? 'no inference outcome recorded' : last.kind.replaceAll('_', ' ')
    );
  if (last?.upstream_request_id) details.push(`provider request ${last.upstream_request_id}`);
  const node = el('small', 'muted', details.join(' · '));
  const logs = [
    ['Output log', attempt.stdout_ref],
    ['Error log', attempt.stderr_ref],
    ['Response', attempt.response_ref]
  ] as const;
  for (const [title, ref] of logs) {
    if (!ref) continue;
    const link = el('a', '', title);
    link.href = '/api/artifacts/' + encodeURIComponent(ref);
    link.download = '';
    node.append(' · ', link);
  }
  return node;
}

/** `processingOn` is whether the library's workers run (the bar's Processing off): a run waiting while they do not
 * says it will not start (#429). */
export async function processingHistory(
  root: HTMLElement,
  projectId: string,
  sourceId: string,
  editionIds: string[],
  refresh: () => Promise<void>,
  processingOn: () => boolean = () => true
) {
  root.append(el('p', 'muted', 'Editing remains available during processing.'));
  // Token accounting lives here, beside the runs, not in the Library (E5). A usage read that fails leaves the runs.
  const usage = el('div', 'processing-usage-slot');
  root.append(usage);
  void api<Usage>(`/projects/${projectId}/token-usage?limit=1`).then(
    result => {
      if (root.isConnected) usage.replaceChildren(usageSummary(result));
    },
    () => {
      if (root.isConnected)
        usage.replaceChildren(el('p', 'muted processing-usage', 'Tokens · could not be read'));
    }
  );
  // Imported English is accepted as it stands; translation runs never take it.
  const imported = await importedEditions(editionIds);
  for (const status of imported) root.append(importedPanel(status, refresh));
  const translatable = editionIds.filter(id => !imported.some(status => status.edition_id === id));
  // A run's progress also updates its Imported English section in place. Refreshes can overlap; only the
  // newest answer so far may draw, so one read before the run finished never replaces a later one. A newer
  // refresh that fails draws nothing and does not discard an older answer still on its way.
  let importedTicket = 0,
    importedDrawn = 0;
  if (imported.length)
    root.addEventListener(
      'kanava:processing-updated',
      () =>
        void (async () => {
          const ticket = ++importedTicket;
          const statuses = await importedEditions(imported.map(item => item.edition_id));
          if (ticket < importedDrawn || !root.isConnected) return;
          importedDrawn = ticket;
          for (const status of statuses)
            root
              .querySelector<HTMLElement>(`.imported-english[data-edition="${status.edition_id}"]`)
              ?.replaceWith(importedPanel(status, refresh));
        })().catch(report)
    );
  const rows = new Map<string, {updated: string; detail: RunDetail; render: (detail: RunDetail) => void}>();
  let on = processingOn();
  const list = el('section', 'processing-history'),
    footer = el('div', 'panel-actions');
  list.setAttribute('aria-label', 'Runs');
  root.append(list, footer);
  let before = 0,
    loading = false,
    total = 0;
  const more = button('Show earlier', () => load(), 'quiet');
  // The bar's status changed: rows whose run changed are read again in place, and the pages you opened stay.
  root.addEventListener(
    'kanava:processing-updated',
    () =>
      void (async () => {
        // Processing turned on or off: waiting runs say again whether they will start.
        if (on !== processingOn()) {
          on = processingOn();
          for (const row of rows.values()) row.render(row.detail);
        }
        const page = await api<JobPage>(
          `/projects/${projectId}/jobs-page?limit=${Math.min(100, Math.max(20, rows.size))}`
        );
        for (const job of page.items) {
          const row = rows.get(job.id);
          if (!row || row.updated === job.updated_at) continue;
          const previous = row.updated,
            detail = await api<RunDetail>(`/jobs/${job.id}/summary`);
          if (root.isConnected && row.updated === previous) {
            row.render(detail);
            row.updated = detail.job.updated_at;
          }
        }
      })().catch(report)
  );
  /** A run's steps open under its line on demand, forty at a time. */
  function steps(card: HTMLElement, job: Job) {
    let cursor = 0,
      busy = false,
      loaded = false;
    const body = el('div', 'run-step-list'),
      next = button('Earlier steps', () => read(), 'quiet');
    body.id = `steps-${job.id}`;
    body.hidden = true;
    body.setAttribute('aria-label', 'Steps');
    body.setAttribute('role', 'group');
    const toggle = button(
      'Steps',
      async () => {
        const open = toggle.getAttribute('aria-expanded') !== 'true';
        toggle.setAttribute('aria-expanded', String(open));
        body.hidden = !open;
        if (open && !loaded) await read();
      },
      'quiet disclosure-toggle run-steps-toggle'
    );
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-controls', body.id);
    card.append(body);
    async function read() {
      if (busy) return;
      busy = true;
      next.disabled = true;
      try {
        const page = await api<StepPage>(`/jobs/${job.id}/steps-page?before=${cursor}&limit=40`);
        if (!root.isConnected) return;
        loaded = true;
        for (const step of page.steps) {
          const [operation, target, range] = step.key.split(':');
          const passage = /^\d+$/.test(target ?? '')
            ? `Passage ${target} · `
            : target === 'batch' && /^\d+-\d+$/.test(range ?? '')
              ? `Passages ${range.replace('-', '–')} · `
              : '';
          const item = el('div', 'step-status');
          item.append(
            el('span', '', passage + label(operation || step.operation, operations)),
            el('span', 'muted', label(step.state, stepStates))
          );
          if (step.error) item.append(el('small', 'finding', step.error.message));
          for (const attempt of step.attempts ?? []) item.append(attemptDetail(attempt));
          body.append(item);
        }
        cursor = page.next_before ?? 0;
        next.remove();
        if (page.next_before !== null) body.append(next);
      } finally {
        busy = false;
        next.disabled = false;
      }
    }
    return toggle;
  }
  async function load() {
    if (loading) return;
    loading = true;
    more.disabled = true;
    try {
      const page = await api<JobPage>(`/projects/${projectId}/jobs-page?before=${before}&limit=20`);
      if (!root.isConnected) return;
      const values = await Promise.all(page.items.map(job => api<RunDetail>(`/jobs/${job.id}/summary`)));
      if (!root.isConnected) return;
      total = page.total;
      for (const detail of values) {
        const job = detail.job,
          card = el('article', 'run-card');
        card.dataset.job = job.id;
        const line = el('div', 'run-line'),
          note = el('div', 'run-note'),
          toggle = steps(card, job);
        const render = (detail: RunDetail) => {
          const job = detail.job,
            run = detail.run,
            error = run?.error ?? null;
          card.dataset.state = job.state;
          const entry = rows.get(job.id);
          if (entry) entry.detail = detail; // Drawn again as it stands when processing turns on or off.
          const stage =
            run && job.state !== 'completed'
              ? label(run.current_stage, stages)
              : run?.current_stage === 'awaiting_human_review'
                ? stages.awaiting_human_review
                : '';
          const state = `${runState(job.state)}${error ? ` · ${reason(error.code)}` : stage ? ` · ${stage}` : ''}`;
          // What ran, on which edition, how it ended, how many passages, how long, and when (coherence review W5).
          line.replaceChildren(
            el('span', 'run-kind', detail.imported ? 'Imported English' : label(job.kind, kinds))
          );
          if (detail.editions?.length)
            line.append(el('span', 'run-edition muted', detail.editions.join(' · ')));
          line.append(el('span', 'run-state', state));
          if (run && (job.kind === 'pipeline' || detail.imported) && run.total_segments)
            line.append(
              el(
                'span',
                'run-progress muted',
                `${run.completed_segments} / ${run.total_segments}${run.failed_segments ? ` · ${run.failed_segments} failed` : ''}`
              )
            );
          else if (detail.segment_id !== undefined)
            line.append(el('span', 'run-passage muted', passageLabel(detail.segment_id)));
          const minutes = (Date.parse(job.updated_at) - Date.parse(job.created_at)) / 60000;
          if (['completed', 'cancelled', 'failed'].includes(job.state) && Number.isFinite(minutes))
            line.append(
              el(
                'span',
                'run-duration muted',
                minutes < 1
                  ? 'under a minute'
                  : minutes < 90
                    ? `${Math.round(minutes)} min`
                    : `${Math.round(minutes / 60)} h`
              )
            );
          line.append(timestamp(job.updated_at, 'run-when muted'));
          const actions = el('span', 'run-actions');
          for (const action of ['running', 'queued'].includes(job.state)
            ? ['pause', 'cancel']
            : ['paused', 'failed', 'blocked'].includes(job.state)
              ? ['resume', 'cancel']
              : job.state === 'cancelled'
                ? ['resume']
                : []) {
            actions.append(
              button(
                action[0].toUpperCase() + action.slice(1),
                async () => {
                  await api(`/jobs/${job.id}/control`, 'POST', {action});
                  if (root.isConnected) render(await api<RunDetail>(`/jobs/${job.id}/summary`));
                },
                'quiet'
              )
            );
          }
          line.append(actions, toggle);
          note.replaceChildren();
          if (error) note.append(el('p', 'finding', error.message));
          if (job.state === 'queued' && !processingOn())
            note.append(el('p', 'muted', 'Will not start until processing is on.'));
          if (detail.worker_error) note.append(el('p', 'muted', detail.worker_error));
          if (detail.alert) {
            const {state, error: deliveryError} = detail.alert;
            const message =
              state === 'sent'
                ? 'Failure email accepted by Resend.'
                : state === 'failed'
                  ? `Failure email could not be sent.${deliveryError ? ` (${deliveryError})` : ''}`
                  : 'Failure email pending.';
            note.append(el('p', state === 'failed' ? 'finding' : 'muted', message));
            if (detail.alert.missing_account_address) {
              note.append(
                el(
                  'p',
                  'finding',
                  'This account has no configured alert address. Only the superadmin was included.'
                )
              );
            }
          }
          note.hidden = !note.childElementCount;
        };
        render(detail);
        rows.set(job.id, {updated: job.updated_at, detail, render});
        card.prepend(line, note);
        list.append(card);
      }
      before = page.next_before ?? 0;
      footer.replaceChildren();
      footer.append(el('small', 'muted', `Showing ${list.querySelectorAll('.run-card').length} of ${total}`));
      if (page.next_before !== null) footer.append(more);
    } finally {
      loading = false;
      more.disabled = false;
    }
  }
  // The place's main action, at the end of what it acts on and to the right (client.ts actionBar).
  // Only when there is something to translate: every passage of a translatable edition without an accepted translation.
  const status = translatable.length
    ? await api<{editions?: {translation_edition_id: string; total: number | null; accepted: number}[]}>(
        `/projects/${projectId}/status`
      ).catch(() => null)
    : null;
  const waiting =
    !status?.editions ||
    status.editions.some(
      e => translatable.includes(e.translation_edition_id) && e.total !== null && e.accepted < e.total
    );
  if (translatable.length && waiting)
    root.append(
      actionBar(
        button(
          'Translate untranslated passages',
          async () => {
            await api(`/projects/${projectId}/process`, 'POST', {
              source_edition_id: sourceId,
              edition_ids: translatable
            });
            if (root.isConnected) await refresh();
          },
          'primary'
        )
      )
    );
  await load();
}
