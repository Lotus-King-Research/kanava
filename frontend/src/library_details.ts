import {api, button, el} from './client';
import {timestamp} from './dates';
import {count} from './labels';
import type {EditionProgress, TextStatus} from './processing_status';
import {pipelineStages} from './project_pipeline';
import type {ProjectDetail} from './types';

export type Counts = Record<'untranslated' | 'draft' | 'alignment' | 'ai_findings' | 'policy_updates' | 'not_ready' | 'ready', number>;
export interface Overview extends Counts {
  total: number | null; with_text: number; accepted: number; open_threads: number; waiting?: number;
  assignments: Record<string, number>; last_activity_at: string | null; attention: string[]; priority: number;
  source_name: string | null; archived: boolean;
}
/** One project in the Library: the desk summary with its overview (GET /api/library/desk?overview=true). */
export interface Summary extends TextStatus {overview: Overview; editions: (EditionProgress & {counts: Counts; waiting?: {count: number; first: number | null}})[]}
interface UsageTotals {
  items: number; coverage: Record<'reported' | 'partial' | 'unknown' | 'not_started', number>;
  tokens: Record<string, {reported_tokens: number; unknown_items: number}>;
}
interface Usage {totals: UsageTotals; by_operation: Record<string, UsageTotals>}
interface Host {open(id: string): unknown; settings(id: string): unknown}
const format = new Intl.NumberFormat();
export const n = (value: number) => format.format(value);
export const pair = (value: number, total: number | null) => total === null ? '—' : `${n(value)} / ${n(total)}`;
/** An edition's review counts, each with its unit, as Ready counts them. */
export const editionCounts = (counts: Counts) => [count(counts.draft, 'draft'), count(counts.alignment, 'passage needs alignment', 'passages need alignment'),
  count(counts.ai_findings, 'passage with findings', 'passages with findings'), count(counts.policy_updates, 'passage with glossary or guideline updates', 'passages with glossary or guideline updates')].join(' · ');

/** Whether the reader's selection reaches into a node. */
export function selected(node: Node) {
  const selection = getSelection();
  if (!selection || selection.isCollapsed) return false;
  for (let i = 0; i < selection.rangeCount; i++) if (selection.getRangeAt(i).intersectsNode(node)) return true;
  return false;
}
/** Focus or a selection inside: background refreshes leave it alone. */
export const interacting = (node: HTMLElement) => node.contains(document.activeElement) || selected(node);

/** A Library row's details, behind its chevron: editions and review, activity and usage, and the project's settings.
 * They are read when they open and again when the row's numbers change; every count comes from the backend. */
export class LibraryDetails {
  private ticket = 0;
  private loading = false;
  private key = '';
  constructor(readonly cell: HTMLElement, private project: string, private host: Host) {}
  /** Whether the details have been read once; failed or unread details retry on the next refresh. */
  get loaded() {return !!this.key;}

  /** Editions & review, from the row's summary. */
  static editions(container: HTMLElement, summary: Summary) {
    const content = JSON.stringify([summary.editions, summary.overview.open_threads, summary.overview.assignments]);
    if (container.dataset.content === content) return;
    container.dataset.content = content;
    container.replaceChildren(el('h3', '', 'Editions & review'));
    for (const e of summary.editions) {
      container.append(el('h4', '', `${e.name} · ${e.target_language}`), el('p', '', e.total === null ? 'Not divided into passages yet' :
        `${pair(e.total - e.counts.untranslated, e.total)} with text · ${n(e.accepted)} accepted · ${n(e.ready)} Ready`),
      el('p', 'muted', editionCounts(e.counts)));
    }
    const o = summary.overview;
    container.append(el('p', '', `${n(o.open_threads)} open notes · ` + Object.entries(o.assignments).map(([who, count]) => `${n(count)} ${who === 'unassigned' ? who : 'for ' + who}`).join(' · ')));
  }

  /** The row's numbers changed: shown details follow, unless someone is reading or using them. */
  summarised(summary: Summary) {
    const editions = this.cell.querySelector<HTMLElement>('.projects-editions');
    if (editions && !interacting(this.cell)) LibraryDetails.editions(editions, summary);
  }

  async load(summary: Summary, refresh = false, background = false) {
    const id = this.project, cell = this.cell;
    if (background && (this.loading || interacting(cell))) return;
    const ticket = ++this.ticket;
    this.loading = true; cell.setAttribute('aria-busy', 'true');
    const policyEditions = summary.editions;
    if (!refresh) this.key = '';
    if (!refresh || !this.key) cell.replaceChildren(el('p', 'muted', 'Loading project details…'));
    try {
      const [detail, usage, jobs, contexts] = await Promise.all([
        api<ProjectDetail>(`/projects/${id}`), api<Usage>(`/projects/${id}/token-usage?limit=1`),
        api<{items: {kind: string; state: string; updated_at: string}[]}>(`/projects/${id}/jobs-page?limit=1`),
        Promise.all(policyEditions.map(e => api<{effective: {collections: {name: string; revision: number}[]}}>(`/editions/${e.translation_edition_id}/policy-context?summary=true`))),
      ]);
      if (!cell.isConnected || cell.closest('[hidden]') || ticket !== this.ticket) return;
      // Check again after reading: focus or selection may have moved while requests were pending.
      if (background && interacting(cell)) return;
      cell.querySelector('.projects-detail-error')?.remove();
      const key = JSON.stringify([detail, usage, jobs, contexts]);
      if (refresh && key === this.key) return;
      const columns = el('div', 'projects-details'), editions = el('section', 'projects-editions'); LibraryDetails.editions(editions, summary);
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
      if (!project.archived) actions.append(button('Open project', () => {void this.host.open(id);}, 'primary'));
      actions.append(button('Project settings', () => {void this.host.settings(id);}, 'quiet'));
      settings.append(actions);
      columns.append(editions, activity, settings); cell.replaceChildren(columns); this.key = key;
    } catch (error) {
      if (!cell.isConnected || ticket !== this.ticket) return;
      if (background && interacting(cell)) return;
      const message = el('div', 'projects-detail-error'); message.setAttribute('role', 'alert');
      message.append(el('p', '', `Could not load details. ${error instanceof Error ? error.message : ''}`), button('Retry details', () => this.load(summary), 'quiet'));
      cell.querySelector('.projects-detail-error')?.remove();
      if (!this.key) cell.replaceChildren();
      cell.append(message);
    } finally {if (ticket === this.ticket) {this.loading = false; cell.removeAttribute('aria-busy');}}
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
