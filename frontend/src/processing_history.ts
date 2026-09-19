import {api, button, el, notify, report} from './client';
import type {Job, RunDetail} from './types';
interface JobPage {items: Job[]; total: number; next_before: number | null}
interface StepPage extends RunDetail {next_before: number | null}

export async function processingHistory(root: HTMLElement, projectId: string, sourceId: string,
  editionIds: string[], refresh: () => Promise<void>) {
  root.append(el('p', 'muted', 'Machine stages run sequentially through the configured CLI. Editing remains available. History is loaded in bounded pages.'));
  root.append(button('Check CLI connection', async () => {
    const result = await api<{cli_version: string; authentication: string}>('/execution/preflight');
    notify(`${result.cli_version} · signed in through ${result.authentication}`);
  }, 'quiet'));
  const list = el('section', 'processing-history'), footer = el('div', 'panel-actions'); root.append(list, footer);
  let before = 0, loading = false;
  const more = button('Older processing runs', () => load(), 'quiet');
  async function stageHistory(details: HTMLDetailsElement, job: Job) {
    let cursor = 0, busy = false, loaded = false;
    const body = el('div'), next = button('Older stage records', () => read(), 'quiet');
    details.append(body);
    async function read() {
      if (busy) return; busy = true; next.disabled = true;
      try {
        const page = await api<StepPage>(`/jobs/${job.id}/steps-page?before=${cursor}&limit=40`);
        if (!root.isConnected) return;
        loaded = true;
        for (const step of page.steps) {
          const item = el('div', 'step-status'); item.append(el('span', '', step.key), el('span', 'muted', step.state));
          if (step.error) item.append(el('small', 'finding', step.error.message)); body.append(item);
        }
        cursor = page.next_before ?? 0; next.remove(); if (page.next_before !== null) details.append(next);
      } finally {busy = false; next.disabled = false;}
    }
    details.addEventListener('toggle', () => {if (details.open && !loaded) void read().catch(report);});
  }
  async function load() {
    if (loading) return; loading = true; more.disabled = true;
    try {
      const page = await api<JobPage>(`/projects/${projectId}/jobs-page?before=${before}&limit=20`);
      if (!root.isConnected) return;
      const values = await Promise.all(page.items.map(job => api<RunDetail>(`/jobs/${job.id}/summary`)));
      if (!root.isConnected) return;
      for (const detail of values) {
        const job = detail.job, card = el('article', 'run-card'); card.dataset.job = job.id;
        card.append(el('p', 'eyebrow', `${job.kind} · ${job.state}`), el('h3', '', detail.run?.current_stage.replaceAll('_', ' ') ?? 'Queued for processing'));
        if (detail.run) {
          const progress = el('progress'); progress.max = Math.max(1, detail.run.total_segments); progress.value = detail.run.completed_segments;
          progress.setAttribute('aria-label', 'Completed passages');
          card.append(progress, el('p', 'muted', `${detail.run.completed_segments} of ${detail.run.total_segments} passages · ${detail.run.failed_segments} with failed stages`));
        }
        if (detail.run?.error) card.append(el('p', 'finding', detail.run.error.message));
        if (detail.worker_error) card.append(el('p', 'muted', detail.worker_error));
        const actions = el('div', 'panel-actions');
        for (const action of (['running', 'queued'].includes(job.state) ? ['pause', 'cancel'] : ['paused', 'cancelled', 'failed', 'blocked'].includes(job.state) ? ['resume', 'cancel'] : [])) {
          actions.append(button(action[0].toUpperCase() + action.slice(1), async () => {
            await api(`/jobs/${job.id}/control`, 'POST', {action}); if (root.isConnected) await refresh();
          }, 'quiet'));
        }
        const steps = el('details'); steps.append(el('summary', '', 'Stage details'));
        void stageHistory(steps, job); card.append(actions, steps); list.append(card);
      }
      before = page.next_before ?? 0; footer.replaceChildren();
      footer.append(el('small', 'muted', `${list.querySelectorAll('.run-card').length} of ${page.total} retained runs`));
      if (page.next_before !== null) footer.append(more);
    } finally {loading = false; more.disabled = false;}
  }
  root.append(button('Process missing translations', async () => {
    await api(`/projects/${projectId}/process`, 'POST', {source_edition_id: sourceId, edition_ids: editionIds});
    if (root.isConnected) await refresh();
  }, 'primary'));
  await load();
}
