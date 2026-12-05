import {api, button, el} from './client';
import {iconButton} from './navigation_icons';
import {timestamp} from './dates';
import {describe, type EditionProgress, type TextStatus} from './processing_status';
import {pipelineStages} from './project_pipeline';
import {count} from './labels';
import {ProjectReady} from './project_ready';
import type {Project, ProjectDetail} from './types';

type Counts = Record<'untranslated' | 'draft' | 'alignment' | 'ai_findings' | 'policy_updates' | 'not_ready' | 'ready', number>;
interface Overview extends Counts {
  total: number | null; with_text: number; accepted: number; open_threads: number;
  assignments: Record<string, number>; last_activity_at: string | null; attention: string[]; priority: number;
  source_name: string | null; archived: boolean;
}
interface Summary extends TextStatus {overview: Overview; editions: (EditionProgress & {counts: Counts})[]}
interface UsageTotals {
  items: number; coverage: Record<'reported' | 'partial' | 'unknown' | 'not_started', number>;
  tokens: Record<string, {reported_tokens: number; unknown_items: number}>;
}
interface Usage {totals: UsageTotals; by_operation: Record<string, UsageTotals>}
interface Host {open(id: string): Promise<void>; settings(id: string): Promise<void>}
interface Row {
  node: HTMLTableRowElement; detail: HTMLTableRowElement; summary: Summary; toggle: HTMLButtonElement;
  ticket: number; loading: boolean; detailKey: string; approval: ProjectReady;
}
const format = new Intl.NumberFormat();
const n = (value: number) => format.format(value);
const pair = (count: number, total: number | null) => total === null ? '—' : `${n(count)} / ${n(total)}`;

/** A library overview over the current text area. All counts and review authority come from the backend. */
export class ProjectsView {
  private readonly status = el('p', 'projects-status muted', 'Loading projects…');
  private readonly body = el('tbody');
  private readonly headings = new Map<string, HTMLTableCellElement>();
  private rows = new Map<string, Row>();
  private timer = 0;
  private disposed = false;
  private loading = false;
  private forceDetails = false;
  private sort = 'attention';
  private page = 0;
  private archived = false;
  private readonly paging = el('div', 'projects-paging');
  private readonly error = el('div', 'projects-error');

  constructor(private root: HTMLElement, private host: Host) {}
  async mount() {
    this.root.classList.add('projects-view'); this.status.setAttribute('role', 'status');
    const toolbar = el('div', 'projects-toolbar');
    const archived = el('input'); archived.type = 'checkbox';
    archived.onchange = () => {this.archived = archived.checked; this.page = 0; this.order(); this.count();};
    const show = el('label', 'projects-archived'); show.append(archived, el('span', '', 'Show archived'));
    const tools = el('div', 'projects-tools'); tools.append(show, button('Refresh', () => this.refresh(), 'quiet'));
    toolbar.append(this.status, tools);
    const table = el('table', 'projects-table'); table.setAttribute('aria-label', 'Projects');
    const head = el('tr');
    for (const [key, title] of [['title', 'Project'], ['', 'Text present'], ['', 'Accepted'], ['', 'Ready'], ['threads', 'Open notes'], ['attention', 'Activity & attention'], ['activity', 'Last activity'], ['', 'Actions']]) {
      const th = el('th'); th.scope = 'col';
      if (key) {
        th.append(button(title, () => {this.sort = key; this.page = 0; this.order();}, 'quiet'));
        this.headings.set(key, th);
      } else th.textContent = title;
      if (title === 'Actions') th.classList.add('projects-actions-head');
      head.append(th);
    }
    const thead = el('thead'); thead.append(head); table.append(thead, this.body);
    const scroll = el('div', 'projects-table-scroll'); scroll.append(table);
    this.root.replaceChildren(toolbar, this.error, scroll, this.paging,
      el('p', 'muted projects-caption', 'Coverage counts passages across current editions of the selected source. Open notes count project review obligations across all source versions; replies are excluded. Ready counts passages a person marked Ready.'));
    await this.refresh();
    if (!this.disposed) this.timer = window.setInterval(() => {if (!document.hidden) void this.refresh(true);}, 15000);
  }
  dispose() {this.disposed = true; clearInterval(this.timer);}

  private async refresh(background = false) {
    if (this.disposed) return;
    if (this.loading) {if (!background) this.forceDetails = true; return;}
    this.loading = true; this.root.setAttribute('aria-busy', 'true');
    try {
      const projects = await api<Project[]>('/projects');
      const summaries: Summary[] = [];
      let asOf: string | null = null;
      // The backend bounds each detailed snapshot to 40 projects.
      for (let offset = 0; offset < projects.length; offset += 40) {
        if (this.disposed) return;
        const ids = projects.slice(offset, offset + 40).map(p => p.project_id).join(',');
        const page = await api<{projects: Record<string, Summary>; as_of: string}>('/library/desk?' + new URLSearchParams({ids, overview: 'true'}));
        asOf ??= page.as_of;
        summaries.push(...Object.values(page.projects));
      }
      if (this.disposed) return;
      const ids = new Set(summaries.map(p => p.project_id));
      for (const [id, row] of this.rows) if (!ids.has(id)) {row.node.remove(); row.detail.remove(); this.rows.delete(id);}
      for (const summary of summaries) {
        let row = this.rows.get(summary.project_id);
        if (!row) {
          row = this.create(summary); this.rows.set(summary.project_id, row);
        }
        row.summary = summary; this.update(row, background && !this.forceDetails);
      }
      this.error.replaceChildren();
      this.asOf = asOf; this.count();
      // Keep focused controls and expanded details in place during background refreshes.
      if (!this.body.childElementCount) this.order();
      else this.order(false, background && !this.forceDetails);
    } catch (error) {
      if (!this.disposed) {
        this.error.setAttribute('role', 'alert');
        this.error.replaceChildren(el('p', '', `Could not refresh projects. ${error instanceof Error ? error.message : ''}`), button('Retry', () => this.refresh(), 'quiet'));
        if (!this.rows.size) this.status.textContent = 'Projects unavailable';
      }
    } finally {this.loading = false; this.forceDetails = false; this.root.removeAttribute('aria-busy');}
  }

  private asOf: string | null = null;
  /** How many projects the table shows, their open notes, and when the counts were read. */
  private count() {
    const shown = [...this.rows.values()].map(row => row.summary).filter(p => this.archived || !p.overview.archived);
    this.status.replaceChildren(document.createTextNode(`${n(shown.length)} ${shown.length === 1 ? 'project' : 'projects'} · ${n(shown.reduce((sum, p) => sum + p.overview.open_threads, 0))} open notes`));
    if (this.asOf) this.status.append(document.createTextNode(' · Updated '), timestamp(this.asOf));
  }

  private create(summary: Summary): Row {
    const node = el('tr'); node.dataset.project = summary.project_id;
    const detail = el('tr', 'projects-detail'); detail.hidden = true;
    const cell = el('td'); cell.colSpan = 8; cell.id = 'project-detail-' + summary.project_id; detail.append(cell);
    const toggle = button(summary.title, async () => {
      detail.hidden = !detail.hidden; toggle.setAttribute('aria-expanded', String(!detail.hidden));
      if (!detail.hidden) await this.loadDetails(row);
    }, 'quiet projects-name');
    toggle.setAttribute('aria-expanded', 'false'); toggle.setAttribute('aria-controls', cell.id);
    const heading = el('th'); heading.scope = 'row'; heading.append(toggle); node.append(heading);
    for (let column = 1; column < 7; column++) node.append(el('td'));
    // Open and Project settings are on the row itself, a step from the table.
    const actions = el('td', 'projects-row-actions'), id = summary.project_id;
    const approval = new ProjectReady(id, () => this.refresh());
    const open = iconButton('navigate', 'Open project', () => this.host.open(id)), settings = iconButton('settings', 'Project settings', () => this.host.settings(id));
    open.classList.add('projects-open'); toggle.id = `projects-title-${id}`; for (const control of [open, settings]) control.setAttribute('aria-describedby', toggle.id);
    actions.append(approval.root, open, settings); node.append(actions);
    const row = {node, detail, toggle, summary, ticket: 0, loading: false, detailKey: '', approval};
    return row;
  }

  private selected(node: Node) {
    const selection = getSelection();
    if (!selection || selection.isCollapsed) return false;
    for (let i = 0; i < selection.rangeCount; i++) if (selection.getRangeAt(i).intersectsNode(node)) return true;
    return false;
  }

  private interacting(node: HTMLElement) {return node.contains(document.activeElement) || this.selected(node);}

  private update(row: Row, background = false) {
    if (background && this.selected(row.node)) return;
    const p = row.summary, o = p.overview;
    const title = el('span', 'projects-title', p.title); if (/[ༀ-࿿]/u.test(p.title)) title.lang = 'bo';
    const names = el('span', 'projects-names'); names.append(title);
    if (p.english_title) names.append(el('span', 'projects-english', p.english_title));
    if (o.archived) names.append(el('span', 'muted projects-english', 'Archived'));
    row.toggle.replaceChildren(names); row.toggle.setAttribute('aria-label', p.title + (o.archived ? ' · archived' : ''));
    const cells = row.node.cells;
    cells[1].textContent = pair(o.with_text, o.total);
    if (o.total) {const progress = el('progress', 'projects-meter'); progress.max = o.total; progress.value = o.with_text; progress.setAttribute('aria-label', `${p.title}: passages with text`); cells[1].append(progress);}
    cells[2].textContent = o.total === null ? '—' : n(o.accepted);
    cells[3].textContent = o.total === null ? '—' : n(o.ready);
    cells[4].textContent = n(o.open_threads);
    const activity = describe(p.processing);
    const line = el('span', 'projects-activity', activity.text); line.dataset.tone = activity.tone;
    cells[5].replaceChildren(line, el('span', 'muted projects-attention', o.attention.join(' · ')));
    cells[6].replaceChildren(o.last_activity_at ? timestamp(o.last_activity_at) : document.createTextNode('—'));
    const current = row.detail.querySelector('.projects-editions');
    if (current && (!background || !this.interacting(row.detail))) this.editions(current as HTMLElement, p);
  }

  private order(reorder = true, background = false) {
    const rows = [...this.rows.values()];
    if (reorder || !this.body.childElementCount) {
      const compare = (a: Row, b: Row) => this.sort === 'title' ? a.summary.title.localeCompare(b.summary.title)
        : this.sort === 'threads' ? b.summary.overview.open_threads - a.summary.overview.open_threads
        : this.sort === 'activity' ? (b.summary.overview.last_activity_at ?? '').localeCompare(a.summary.overview.last_activity_at ?? '')
        : Number(a.summary.overview.archived) - Number(b.summary.overview.archived) || a.summary.overview.priority - b.summary.overview.priority || b.summary.overview.open_threads - a.summary.overview.open_threads;
      rows.sort((a, b) => compare(a, b) || a.summary.title.localeCompare(b.summary.title));
      this.body.replaceChildren(...rows.flatMap(row => [row.node, row.detail]));
    } else {
      this.body.querySelector('.projects-empty')?.remove();
      for (const row of rows) if (!row.node.isConnected) this.body.append(row.node, row.detail);
    }
    const ordered = [...this.body.querySelectorAll<HTMLTableRowElement>('tr[data-project]')].filter(node => {
      const shown = this.archived || !this.rows.get(node.dataset.project!)!.summary.overview.archived;
      if (!shown) {node.hidden = true; this.rows.get(node.dataset.project!)!.detail.hidden = true;}
      return shown;
    });
    this.page = Math.min(this.page, Math.max(0, Math.ceil(ordered.length / 40) - 1));
    ordered.forEach((node, index) => {
      const row = this.rows.get(node.dataset.project!)!, visible = index >= this.page * 40 && index < (this.page + 1) * 40;
      node.hidden = !visible; row.detail.hidden = !visible || row.toggle.getAttribute('aria-expanded') !== 'true';
      if (visible) row.approval.update(row.summary.project_ready);
      if (!row.detail.hidden) void this.loadDetails(row, true, background);
    });
    if (!ordered.length) {const empty = el('tr', 'projects-empty'), cell = el('td', 'muted', rows.length ? 'Every project is archived. Select Show archived to see them.' : 'No projects yet. Select New project to start one.'); cell.colSpan = 8; empty.append(cell); this.body.replaceChildren(empty);}
    for (const [key, th] of this.headings) {if (key === this.sort) th.setAttribute('aria-sort', key === 'title' ? 'ascending' : key === 'attention' ? 'other' : 'descending'); else th.removeAttribute('aria-sort');}
    this.paging.replaceChildren();
    if (ordered.length > 40) {
      const previous = button('Previous projects', () => {this.page--; this.order(false);}, 'quiet'); previous.disabled = !this.page;
      const next = button('Next projects', () => {this.page++; this.order(false);}, 'quiet'); next.disabled = (this.page + 1) * 40 >= ordered.length;
      this.paging.append(previous, el('span', 'muted', `${this.page + 1} / ${Math.ceil(ordered.length / 40)}`), next);
    }
  }

  private editions(container: HTMLElement, summary: Summary) {
    const content = JSON.stringify([summary.editions, summary.overview.open_threads, summary.overview.assignments]);
    if (container.dataset.content === content) return;
    container.dataset.content = content;
    container.replaceChildren(el('h3', '', 'Editions & review'));
    for (const e of summary.editions) {
      container.append(el('h4', '', `${e.name} · ${e.target_language}`), el('p', '', e.total === null ? 'Not divided into passages yet' :
        `${pair(e.total - e.counts.untranslated, e.total)} with text · ${n(e.accepted)} accepted · ${n(e.ready)} Ready`),
      el('p', 'muted', [count(e.counts.draft, 'draft'), count(e.counts.alignment, 'passage needs alignment', 'passages need alignment'),
        count(e.counts.ai_findings, 'passage with findings', 'passages with findings'), count(e.counts.policy_updates, 'passage with glossary or guideline updates', 'passages with glossary or guideline updates')].join(' · ')));
    }
    const o = summary.overview;
    container.append(el('p', '', `${n(o.open_threads)} open notes · ` + Object.entries(o.assignments).map(([who, count]) => `${n(count)} ${who === 'unassigned' ? who : 'for ' + who}`).join(' · ')));
  }

  private async loadDetails(row: Row, refresh = false, background = false) {
    const id = row.summary.project_id, cell = row.detail.cells[0];
    if (background && (row.loading || this.interacting(cell))) return;
    const ticket = ++row.ticket;
    row.loading = true; cell.setAttribute('aria-busy', 'true');
    const policyEditions = row.summary.editions;
    if (!refresh) row.detailKey = '';
    if (!refresh || !row.detailKey) cell.replaceChildren(el('p', 'muted', 'Loading project details…'));
    try {
      const [detail, usage, jobs, contexts] = await Promise.all([
        api<ProjectDetail>(`/projects/${id}`), api<Usage>(`/projects/${id}/token-usage?limit=1`),
        api<{items: {kind: string; state: string; updated_at: string}[]}>(`/projects/${id}/jobs-page?limit=1`),
        Promise.all(policyEditions.map(e => api<{effective: {collections: {name: string; revision: number}[]}}>(`/editions/${e.translation_edition_id}/policy-context?summary=true`))),
      ]);
      if (this.disposed || row.toggle.getAttribute('aria-expanded') !== 'true' || ticket !== row.ticket) return;
      // Check again after reading: focus or selection may have moved while requests were pending.
      if (background && this.interacting(cell)) return;
      cell.querySelector('.projects-detail-error')?.remove();
      const key = JSON.stringify([detail, usage, jobs, contexts]);
      if (refresh && key === row.detailKey) return;
      const columns = el('div', 'projects-details'), editions = el('section', 'projects-editions'); this.editions(editions, row.summary);
      const activity = el('section'); activity.append(el('h3', '', 'Activity & usage'));
      const latest = jobs.items[0]; if (latest) {const line = el('p', '', `${latest.kind.replaceAll('_', ' ')} · ${latest.state} · `); line.append(timestamp(latest.updated_at)); activity.append(line);}
      this.usage(activity, usage.totals);
      if (Object.keys(usage.by_operation).length) {const operations = el('details'); operations.append(el('summary', '', 'Usage by operation')); for (const [key, totals] of Object.entries(usage.by_operation)) {operations.append(el('h4', '', key.replaceAll('_', ' '))); this.usage(operations, totals);} activity.append(operations);}
      const project = detail.project, settings = el('section'); settings.append(el('h3', '', 'Project settings'));
      const source = detail.source_editions.find(s => s.source_edition_id === project.selected_source_edition_id);
      settings.append(el('p', '', `Source: ${source?.name ?? 'Unavailable'}`));
      if (project.author) settings.append(el('p', '', `Author: ${project.author}`));
      if (project.description) settings.append(el('p', '', project.description));
      const mode = project.processing?.mode ?? 'segment';
      settings.append(el('p', '', `Processing: ${mode === 'batch' ? 'Batch · ' + project.processing!.batch_size + ' passages' : mode === 'whole' ? 'Whole text' : 'Passage by passage'}`));
      settings.append(el('p', '', pipelineStages.map(([key, title]) => `${title}: ${detail.pipeline[key] ? 'on' : 'off'}`).join(' · ')));
      if (project.auto_fix?.enabled) settings.append(el('p', '', `Auto-fix: up to ${project.auto_fix.rounds} rounds`));
      contexts.forEach((context, index) => {
        settings.append(el('h4', '', `Glossary & guidelines · ${policyEditions[index].name}`),
          el('p', 'muted', context.effective.collections.map(p => `${p.name} · revision ${p.revision}`).join(' · ') || 'No glossary or guideline collections selected'));
      });
      const actions = el('div', 'projects-actions');
      if (!project.archived) actions.append(button('Open project', () => this.host.open(id), 'primary'));
      actions.append(button('Project settings', () => this.host.settings(id), 'quiet'));
      settings.append(actions);
      columns.append(editions, activity, settings); cell.replaceChildren(columns); row.detailKey = key;
    } catch (error) {
      if (this.disposed || row.toggle.getAttribute('aria-expanded') !== 'true' || ticket !== row.ticket) return;
      if (background && this.interacting(cell)) return;
      const message = el('div', 'projects-detail-error'); message.setAttribute('role', 'alert');
      message.append(el('p', '', `Could not load details. ${error instanceof Error ? error.message : ''}`), button('Retry details', () => this.loadDetails(row), 'quiet'));
      cell.querySelector('.projects-detail-error')?.remove();
      if (!row.detailKey) cell.replaceChildren();
      cell.append(message);
    } finally {if (ticket === row.ticket) {row.loading = false; cell.removeAttribute('aria-busy');}}
  }

  private usage(root: HTMLElement, totals: UsageTotals) {
    if (!totals.items) {root.append(el('p', 'muted', 'No usage recorded')); return;}
    const input = totals.tokens.input_tokens, output = totals.tokens.output_tokens;
    const reported = totals.coverage.reported + totals.coverage.partial;
    root.append(el('p', '', reported ? `${input.unknown_items || output.unknown_items ? '≥ ' : ''}${n(input.reported_tokens + output.reported_tokens)} reported tokens` : 'Usage unreported'));
    if (reported) root.append(el('p', 'muted', `${n(input.reported_tokens)} input · ${n(output.reported_tokens)} output`));
    root.append(el('p', 'muted', `${n(totals.coverage.reported)} fully reported · ${n(totals.coverage.partial)} partial · ${n(totals.coverage.unknown)} unknown · ${n(totals.coverage.not_started)} not started`));
  }
}
