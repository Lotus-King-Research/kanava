import {api, button, el, notify} from './client';
import {pipelineSummary, type PipelineState} from './project_pipeline';
import type {ProjectReadyProgress} from './project_ready';

/** The bar's processing status (H1): what the AI is doing for this text, at a glance, and a way on
 * when it needs you. The summary comes from /projects/{id}/status (kanava/desk.py). */
export interface ProcessingSummary {
  state: 'idle' | 'running' | 'queued' | 'paused' | 'blocked' | 'failed';
  counts: Record<'running' | 'queued' | 'paused' | 'blocked' | 'failed', number>;
  active: {
    job_id: string;
    kind: string;
    state: string;
    stage: string | null;
    segment: number | null;
    completed: number;
    total: number;
    failed: number;
    error: {code: string; message: string} | null;
  } | null;
  attention: {job_id: string; kind: string; state: string; error: {code: string; message: string} | null}[];
  worker_running: boolean;
}

/** A translation edition's size and progress, with its translated title and last change (kanava/desk.py). */
export interface EditionProgress {
  translation_edition_id: string;
  name: string;
  target_language: string;
  total: number | null;
  accepted: number;
  ready: number;
  title: string | null;
  last_edited_at: string | null;
}
/** A text at a glance: the bar's poll and each Library entry. */
export interface SourceStatus {
  total: number | null;
  processing: ProcessingSummary | null;
}
export interface TextStatus {
  project_id: string;
  title: string;
  author: string;
  english_title: string | null;
  last_edited_at: string | null;
  editions: EditionProgress[];
  pipeline: PipelineState;
  processing: ProcessingSummary;
  source_status?: SourceStatus;
  text_revision?: number;
  project_ready?: ProjectReadyProgress;
}

/** What /execution/preflight checked: the translation provider, named, and whether that also covers reviews (#325). */
export interface ConnectionCheck {
  cli_version: string;
  provider?: string | null;
  review_provider?: string | null;
}
const providerNames: Record<string, string> = {codex: 'Codex', claude: 'Claude', gemini: 'Gemini'};
export function connectionMessage(result: ConnectionCheck) {
  const name = (provider?: string | null) => (provider ? (providerNames[provider] ?? provider) : 'the AI');
  const checked = `The translation AI is connected: ${name(result.provider)} (${result.cli_version}).`;
  // No review provider means the review slot is unknown or unavailable, never that reviews are covered (#386).
  if (!result.review_provider)
    return (
      checked + ' The review connection is unknown or unavailable, so this check does not cover reviews.'
    );
  if (result.review_provider === result.provider) return checked + ' Reviews use the same connection.';
  return `${checked} Reviews use ${name(result.review_provider)}, which this check does not cover.`;
}

/** What each stage of a translation run is doing, in the translator's words. */
const stages: Record<string, string> = {
  preflight: 'Starting',
  segmentation: 'Dividing into passages',
  tokenization: 'Preparing words',
  translation: 'Translating',
  phonetics: 'Adding phonetics',
  policy_checks: 'Checking terms',
  ai_review: 'Reviewing'
};
/** Work that isn't a run over the whole text, by kind. */
const kinds: Record<string, string> = {
  review: 'Reviewing',
  // The one work still queued under this kind accepts imported English.
  alignment: 'Accepting imported English',
  research: 'Researching',
  annotation: 'Answering a note',
  pipeline: 'Translating',
  passage_fix: 'Fixing passage',
  final_edit: 'Editing Reader edition',
  signoff: 'Preparing sign-off',
  backfill: 'Checking passages'
};
/** Why work stopped, for the chip; the full message is in the popover. */
const reasons: Record<string, string> = {
  RATE_LIMITED: 'rate limited',
  NETWORK_UNAVAILABLE: 'no network',
  AUTHENTICATION_REQUIRED: 'sign-in needed',
  MODEL_UNAVAILABLE: 'model unavailable',
  CONTEXT_TOO_LARGE: 'passage too long',
  CONTEXT_UNVERIFIED: 'context unchecked',
  EXECUTION_DISABLED: 'AI switched off',
  EXECUTION_FAILED: 'AI not found',
  PROJECT_ARCHIVED: 'text archived',
  EDITION_ARCHIVED: 'edition archived',
  STAGE_FAILURES: 'some passages failed'
};
export const reason = (code: string | undefined) =>
  code ? (reasons[code] ?? code.toLowerCase().replaceAll('_', ' ')) : '';

/** The chip's words and tone for a summary. */
export function describe(summary: ProcessingSummary | null): {
  text: string;
  tone: 'idle' | 'busy' | 'attention' | 'off';
} {
  if (!summary) return {text: 'Idle', tone: 'idle'};
  const {state, counts, active} = summary;
  if (state === 'blocked')
    return {
      text: `Blocked · ${reason(active?.error?.code ?? summary.attention[0]?.error?.code) || 'reason unknown'}`,
      tone: 'attention'
    };
  if (state === 'failed')
    return {
      text: active?.failed
        ? `Failed · ${active.failed} ${active.failed === 1 ? 'passage' : 'passages'}`
        : 'Failed',
      tone: 'attention'
    };
  if (state === 'idle') return {text: 'Idle', tone: 'idle'};
  // Work that is waiting while nothing runs it: the library's processing is switched off.
  if (!summary.worker_running && state !== 'running') return {text: 'Processing off', tone: 'off'};
  if (state === 'paused') return {text: 'Paused', tone: 'idle'};
  if (active && (active.state === 'running' || active.total)) {
    const verb =
      active.kind === 'pipeline'
        ? (stages[active.stage ?? ''] ?? 'Translating')
        : (kinds[active.kind] ?? 'Working');
    if (active.kind === 'pipeline' && active.total)
      return {text: `${verb} ${active.completed} / ${active.total}`, tone: 'busy'};
    return {text: active.segment ? `${verb} passage ${active.segment}` : verb, tone: 'busy'};
  }
  return {text: `Waiting · ${counts.queued}`, tone: 'busy'};
}

/** The source preview uses only jobs for that source version. */
export function segmentationStatus(source?: SourceStatus): string {
  if (source?.total === 0) return 'No passages.';
  const summary = source?.processing;
  if (!summary) return 'Checking passage status…';
  switch (summary.state) {
    case 'running':
      return 'Dividing into passages…';
    case 'queued':
      return summary.worker_running ? 'Waiting to divide into passages.' : 'Processing is off.';
    case 'paused':
      return 'Dividing into passages · paused.';
    case 'blocked':
    case 'failed':
      return `Dividing into passages · ${describe(summary).text.toLowerCase()}.`;
    case 'idle':
      return 'Waiting to divide into passages.';
  }
}

/** Starts blocked and failed work again, and says what happened. */
export async function resumeProcessing(projectId: string) {
  const result = await api<{resumed: number}>(`/projects/${projectId}/processing/resume`, 'POST', {});
  notify(
    result.resumed
      ? `Started ${result.resumed === 1 ? 'the stopped work' : `${result.resumed} stopped runs`} again.`
      : 'Nothing needed starting again.'
  );
  return result.resumed;
}

/** The popover under the chip: the current run, what needs you, which pipeline stages are on, and the ways to the full
 * history and to the project's Processing settings, where the pipeline is changed. */
export function processingPanel(
  body: HTMLElement,
  summary: ProcessingSummary | null,
  actions: {
    projectId: string;
    pipeline?: PipelineState;
    history: () => unknown;
    settings?: () => unknown;
    check: () => unknown;
    changed: () => unknown;
  }
) {
  const {text} = describe(summary),
    active = summary?.active ?? null;
  const head = el('div', 'processing-now');
  head.append(el('p', 'processing-title', text));
  if (active?.kind === 'pipeline' && active.total) {
    const bar = el('progress', 'processing-progress');
    bar.max = active.total;
    bar.value = active.completed;
    bar.setAttribute('aria-label', 'Passages done');
    head.append(
      bar,
      el(
        'p',
        'muted',
        `${active.completed} of ${active.total} passages done${active.failed ? ` · ${active.failed} failed` : ''}`
      )
    );
  }
  if (summary && !summary.worker_running && summary.state !== 'idle')
    head.append(el('p', 'muted', 'Queued work is paused while processing is off.'));
  const waiting = summary
    ? [
        summary.counts.queued && `${summary.counts.queued} waiting`,
        summary.counts.paused && `${summary.counts.paused} paused`
      ]
        .filter(Boolean)
        .join(' · ')
    : '';
  if (waiting) head.append(el('p', 'muted', waiting));
  body.replaceChildren(head);
  if (summary?.attention.length) {
    const list = el('ul', 'processing-attention');
    list.setAttribute('aria-label', 'Blocked or failed work');
    for (const item of summary.attention) {
      const entry = el('li');
      entry.append(
        el(
          'span',
          'processing-reason',
          `${item.state === 'blocked' ? 'Blocked' : 'Failed'} · ${kinds[item.kind] ?? 'Processing'}${item.error ? ` · ${reason(item.error.code)}` : ''}`
        )
      );
      if (item.error?.message) entry.append(el('span', 'muted', item.error.message));
      list.append(entry);
    }
    const retry = button(
      'Retry',
      async () => {
        retry.disabled = true;
        try {
          await resumeProcessing(actions.projectId);
          await actions.changed();
        } finally {
          retry.disabled = false;
        }
      },
      'primary'
    );
    body.append(list, retry);
  }
  if (actions.pipeline) {
    const pipeline = el('p', 'processing-pipeline');
    pipeline.append(
      el('span', 'processing-reason', 'Pipeline'),
      el('span', 'muted', pipelineSummary(actions.pipeline))
    );
    body.append(pipeline);
  }
  const more = el('div', 'panel-actions');
  more.append(
    button(
      'Open Processing',
      async () => {
        await actions.history();
      },
      'quiet'
    )
  );
  if (actions.settings) {
    const settings = actions.settings;
    more.append(
      button(
        'Processing settings',
        async () => {
          await settings();
        },
        'quiet'
      )
    );
  }
  more.append(
    button(
      'Check the AI connection',
      async () => {
        await actions.check();
      },
      'quiet'
    )
  );
  body.append(more);
}
