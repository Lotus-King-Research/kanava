import {api, button, el, notify, operation, report} from './client';
import {projectURL} from './project_links';

export interface ProjectReadyProgress {total: number; accepted: number; ready: number}
interface Blocker {
  code: string; message: string; translation_edition_id?: string; segment_ids?: number[]; job_id?: string;
}
interface Readiness {state: 'blocked' | 'eligible' | 'ready'; snapshot_ref?: string | null; blockers?: Blocker[]}

/** The Library's two layouts share the same approval action and server eligibility check. */
export class ProjectReady {
  readonly root = el('div', 'project-ready');
  private readonly mark = button('Mark project Ready', () => this.approve(), 'primary');
  private readonly path: string;
  private state: Readiness | null = null;
  private key = '';
  private reading: AbortController | null = null;
  private saving = false;
  private attempt: {snapshot: string; operation: string} | null = null;

  constructor(private project: string, private changed: () => void | Promise<void>) {
    this.path = `/projects/${encodeURIComponent(project)}/ready`;
    this.root.hidden = true;
  }

  update(progress?: ProjectReadyProgress) {
    if (this.saving) return;
    if (!progress?.total || progress.accepted !== progress.total || progress.ready === progress.total) {
      this.cancelCheck();
      this.show(progress?.total && progress.ready === progress.total ? {state: 'ready'} : null);
      return;
    }
    if (this.state?.state === 'ready') this.show(null);
    void this.check();
  }

  private cancelCheck() {
    this.reading?.abort();
    this.reading = null;
  }

  private async check() {
    if (this.reading || !this.root.isConnected) return;
    const reading = this.reading = new AbortController();
    try {
      const state = await api<Readiness>(this.path, 'GET', undefined, undefined, reading.signal);
      if (this.reading === reading && this.root.isConnected) this.show(state);
    } catch {
      if (this.reading !== reading || !this.root.isConnected) return;
      this.state = null;
      this.key = '';
      this.root.hidden = false;
      this.root.replaceChildren(button('Retry readiness check', () => this.check(), 'quiet'));
    } finally { if (this.reading === reading) this.reading = null; }
  }

  private show(state: Readiness | null) {
    if (state?.state === 'ready') this.attempt = null;
    const key = JSON.stringify(state);
    if (key === this.key) return;
    this.state = state;
    this.key = key;
    this.root.hidden = !state;
    if (!state) this.root.replaceChildren();
    else if (state.state === 'ready') this.root.replaceChildren(el('span', 'project-ready-label', 'Ready'));
    else if (state.state === 'eligible') this.root.replaceChildren(this.mark);
    else {
      const details = el('details', 'project-ready-blockers');
      const list = el('ul');
      for (const blocker of state.blockers ?? []) {
        const row = el('li', '', blocker.message);
        const passage = blocker.segment_ids?.[0];
        const place = blocker.job_id || blocker.code === 'FINAL_EDIT_PENDING' ? 'processing'
          : blocker.code === 'SOURCE_DRAFT_UNCOMMITTED' ? 'source' : undefined;
        if (passage || place) {
          const label = passage ? `Passage ${passage}` : place === 'source' ? 'Edit source' : 'Processing';
          const link = el('a', '', label);
          link.href = projectURL({project: this.project, edition: blocker.translation_edition_id, view: 'editor', passage, place});
          row.append(' ', link);
          if (blocker.segment_ids && blocker.segment_ids.length > 1) row.append(` and ${blocker.segment_ids.length - 1} more`);
        }
        list.append(row);
      }
      details.append(el('summary', '', 'Review blockers'), list);
      this.root.replaceChildren(details);
    }
  }

  private async approve() {
    const snapshot = this.state?.snapshot_ref;
    if (!snapshot || this.saving) return;
    if (this.attempt?.snapshot !== snapshot) this.attempt = {snapshot, operation: operation()};
    this.cancelCheck();
    this.saving = true;
    this.mark.disabled = true;
    try {
      await api(this.path, 'POST', {snapshot_ref: snapshot}, this.attempt.operation);
      this.show({state: 'ready'});
      notify('Project marked Ready.');
    } catch (error) {
      report(error);
      await this.check();
      return;
    } finally {
      this.mark.disabled = false;
      this.saving = false;
    }
    await this.changed();
  }
}
