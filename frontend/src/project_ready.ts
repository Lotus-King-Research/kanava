import {api, button, dialog, dialogActions, el, notify, operation, report} from './client';
import {projectURL} from './project_links';

export interface ProjectReadyProgress {
  total: number;
  accepted: number;
  ready: number;
}

interface Blocker {
  code: string;
  message: string;
  translation_edition_id?: string;
  segment_ids?: number[];
  job_id?: string;
}
interface Edition {
  translation_edition_id: string;
  name: string;
  total: number;
  translated: number;
  reviewed: number;
}
interface Finding {
  translation_edition_id: string;
  segment_id: number;
  state: 'pending' | 'keep' | 'needs_work';
  decision: {reason: string} | null;
}
interface Readiness {
  state: 'manual' | 'blocked' | 'eligible' | 'ready';
  snapshot_ref: string | null;
  total: number;
  ready: number;
  blockers: Blocker[];
  editions: Edition[];
  findings: Finding[];
}

/** Open the current project review from its Library row and approve the displayed snapshot. */
export class ProjectReady {
  readonly root = el('div', 'project-ready');
  private readonly trigger = button('Project sign-off', () => this.open(), 'quiet');
  private readonly label = el('span', 'project-ready-label', 'Ready');
  private readonly path: string;
  private panel: HTMLDialogElement | null = null;
  private readonly content = el('div', 'project-signoff-content');
  private state: Readiness | null = null;
  private reading: AbortController | null = null;
  private saving = false;
  private attempt: {snapshot: string; operation: string} | null = null;

  constructor(
    private project: string,
    private title: string,
    private changed: () => void | Promise<void>
  ) {
    this.path = '/projects/' + encodeURIComponent(project) + '/ready';
    this.root.hidden = true;
  }

  update(progress: ProjectReadyProgress | undefined, enabled: boolean) {
    const complete = !!progress?.total && progress.ready === progress.total;
    this.root.hidden = !complete && !enabled;
    const control = complete ? this.label : this.trigger;
    if (this.root.firstChild !== control) this.root.replaceChildren(control);
    if (this.panel?.open && !this.saving) void this.check();
  }

  private open() {
    if (this.panel?.open) return;
    this.state = null;
    const panel = (this.panel = dialog('Project sign-off', true));
    this.content.replaceChildren(el('p', 'muted', 'Checking the current project…'));
    panel.append(el('p', 'project-signoff-title', this.title), this.content);
    panel.addEventListener(
      'close',
      () => {
        this.reading?.abort();
        this.reading = null;
        this.panel = null;
      },
      {once: true}
    );
    void this.check();
  }

  private async check() {
    if (this.reading || !this.panel?.open) return;
    const reading = (this.reading = new AbortController());
    try {
      const state = await api<Readiness>(this.path, 'GET', undefined, undefined, reading.signal);
      if (this.reading === reading && JSON.stringify(state) !== JSON.stringify(this.state)) {
        this.state = state;
        this.render(state);
      }
    } catch (error) {
      if (!reading.signal.aborted) {
        this.state = null;
        this.content.replaceChildren(
          el('p', '', error instanceof Error ? error.message : 'Project sign-off could not be checked.'),
          button('Retry', () => this.check(), 'quiet')
        );
      }
    } finally {
      if (this.reading === reading) this.reading = null;
    }
  }

  private link(label: string, edition?: string, passage?: number, place?: string) {
    const link = el('a', '', label);
    link.href = projectURL({project: this.project, edition, passage, place, view: 'editor'});
    return link;
  }

  private render(state: Readiness) {
    const name = (id?: string) => state.editions.find(edition => edition.translation_edition_id === id)?.name;
    const summary = el('div', 'project-signoff-summary');
    for (const edition of state.editions) {
      const row = el('div', 'project-signoff-edition');
      row.append(
        el('strong', '', edition.name),
        el(
          'span',
          'muted',
          edition.translated +
            '/' +
            edition.total +
            ' accepted · ' +
            edition.reviewed +
            '/' +
            edition.total +
            ' reviewed'
        )
      );
      summary.append(row);
    }
    const body = el('div', 'project-signoff-review');
    if (state.state === 'blocked') {
      const list = el('ul', 'project-signoff-items');
      const processing = state.blockers.filter(
        blocker =>
          blocker.job_id ||
          blocker.code === 'FINAL_EDIT_PENDING' ||
          blocker.code === 'SIGNOFF_PREPARATION_PENDING'
      );
      if (processing.length) {
        const issue = processing.find(blocker =>
          /^JOB_(FAILED|BLOCKED|PAUSED|CANCELLED)$/.test(blocker.code)
        );
        const row = el('li', '', issue?.message ?? 'Agent processing is still in progress.');
        row.append(' ', this.link('Processing', undefined, undefined, 'processing'));
        list.append(row);
      }
      for (const blocker of state.blockers) {
        if (processing.includes(blocker) || blocker.code === 'SIGNOFF_NEEDS_WORK') continue;
        const row = el('li', '', blocker.message);
        const first = blocker.segment_ids?.[0];
        if (first) {
          const label = [name(blocker.translation_edition_id), 'Passage ' + first]
            .filter(Boolean)
            .join(' · ');
          row.append(' ', this.link(label, blocker.translation_edition_id, first));
          if (blocker.segment_ids!.length > 1) {
            const more = el('details');
            more.append(
              el('summary', '', String(blocker.segment_ids!.length - 1) + ' more passages'),
              ...blocker
                .segment_ids!.slice(1)
                .map(passage => this.link('Passage ' + passage, blocker.translation_edition_id, passage))
            );
            row.append(more);
          }
        } else if (blocker.code === 'SOURCE_DRAFT_UNCOMMITTED') {
          row.append(' ', this.link('Edit source', undefined, undefined, 'source'));
        }
        list.append(row);
      }
      for (const finding of state.findings.filter(item => item.state === 'needs_work')) {
        const row = el('li', '', finding.decision?.reason);
        row.append(
          ' ',
          this.link(
            [name(finding.translation_edition_id), 'Passage ' + finding.segment_id]
              .filter(Boolean)
              .join(' · '),
            finding.translation_edition_id,
            finding.segment_id
          )
        );
        list.append(row);
      }
      body.append(el('h3', '', 'Still to do'), list);
    } else if (state.state === 'eligible') {
      body.append(
        el(
          'p',
          'project-signoff-standing',
          'Agent work is complete. Confirm human sign-off for the current text.'
        )
      );
    } else if (state.state === 'ready') {
      // One for each passage in each edition being signed off (#421).
      body.append(
        el(
          'p',
          'project-signoff-standing',
          `${state.ready}/${state.total} ${state.total === 1 ? 'translation' : 'translations'} Ready.`
        )
      );
    } else {
      body.append(el('p', '', 'Prepare for sign-off is off. Mark passages Ready in Translate.'));
    }
    const kept = state.findings.filter(item => item.state === 'keep');
    if (kept.length) {
      const decisions = el('details', 'project-signoff-decisions');
      decisions.append(el('summary', '', 'Editorial decisions · ' + kept.length));
      const list = el('ul', 'project-signoff-items');
      for (const item of kept) {
        const row = el('li');
        row.append(
          this.link(
            [name(item.translation_edition_id), 'Passage ' + item.segment_id].filter(Boolean).join(' · '),
            item.translation_edition_id,
            item.segment_id
          ),
          el('p', '', item.decision?.reason)
        );
        list.append(row);
      }
      decisions.append(list);
      body.append(decisions);
    }
    this.content.replaceChildren(summary, body);
    const snapshot = state.snapshot_ref;
    if (state.state === 'eligible' && snapshot) {
      const mark = button('Mark project Ready', () => this.approve(snapshot, mark), 'primary');
      this.content.append(dialogActions(mark));
    }
  }

  private async approve(snapshot: string, mark: HTMLButtonElement) {
    if (this.state?.snapshot_ref !== snapshot || this.saving) return;
    if (this.attempt?.snapshot !== snapshot) this.attempt = {snapshot, operation: operation()};
    this.reading?.abort();
    this.reading = null;
    this.saving = true;
    mark.disabled = true;
    try {
      await api(this.path, 'POST', {snapshot_ref: snapshot}, this.attempt.operation);
      this.attempt = null;
      this.panel?.close();
      notify('Project marked Ready.');
    } catch (error) {
      report(error);
      await this.check();
      return;
    } finally {
      mark.disabled = false;
      this.saving = false;
    }
    await this.changed();
  }
}
