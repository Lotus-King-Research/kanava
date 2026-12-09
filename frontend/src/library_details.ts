import {api, button, el} from './client';
import {assignmentLabel, count} from './labels';
import type {EditionProgress, TextStatus} from './processing_status';
import {pipelineStages} from './project_pipeline';
import type {ProjectDetail} from './types';

export type Counts = Record<
  'untranslated' | 'draft' | 'alignment' | 'ai_findings' | 'policy_updates' | 'not_ready' | 'ready',
  number
>;
export interface Overview extends Counts {
  total: number | null;
  with_text: number;
  accepted: number;
  open_threads: number;
  waiting?: number;
  assignments: Record<string, number>;
  last_activity_at: string | null;
  attention: string[];
  priority: number;
  source_name: string | null;
  archived: boolean;
}
/** One project in the Library: the desk summary with its overview (GET /api/library/desk?overview=true). */
export interface Summary extends TextStatus {
  overview: Overview;
  editions: (EditionProgress & {counts: Counts; waiting?: {count: number; first: number | null}})[];
}
const format = new Intl.NumberFormat();
export const n = (value: number) => format.format(value);
export const pair = (value: number, total: number | null) =>
  total === null ? '—' : `${n(value)} / ${n(total)}`;
/** An edition's review counts, each with its unit, as Ready counts them: only those there are, so an edition with
 * nothing pending says nothing (cohesion C2). */
export const editionCounts = (counts: Counts) =>
  (
    [
      [counts.draft, 'draft', 'drafts'],
      [counts.alignment, 'passage needs alignment', 'passages need alignment'],
      [counts.ai_findings, 'passage with findings', 'passages with findings'],
      [counts.policy_updates, 'passage whose instructions changed', 'passages whose instructions changed']
    ] as const
  )
    .filter(([value]) => value > 0)
    .map(([value, one, many]) => count(value, one, many))
    .join(' · ');
/** The open notes and whose turn they are, each part only when there are some; nothing when no note is open. */
export const openNotes = (open: number, assignments: Record<string, number>) =>
  open
    ? [
        count(open, 'open note'),
        ...Object.entries(assignments)
          .filter(([, value]) => value > 0)
          .map(([who, value]) => `${n(value)} ${assignmentLabel(who)}`)
      ].join(' · ')
    : '';

/** Whether the reader's selection reaches into a node. */
export function selected(node: Node) {
  const selection = getSelection();
  if (!selection || selection.isCollapsed) return false;
  for (let i = 0; i < selection.rangeCount; i++)
    if (selection.getRangeAt(i).intersectsNode(node)) return true;
  return false;
}
/** Focus or a selection inside: background refreshes leave it alone. */
export const interacting = (node: HTMLElement) => node.contains(document.activeElement) || selected(node);

/** A Library row's details, behind its chevron: the project's settings and the collections each edition uses, with its
 * open notes. Each edition's numbers are the + rows' alone, and the row's own title and settings icon open the project
 * and its settings, so the details repeat neither (cohesion C1, C3). Runs and the tokens they used are Processing's,
 * inside the text (weak spots E5). The details are read when they open and again when the row's numbers change; every
 * count comes from the backend. */
export class LibraryDetails {
  private ticket = 0;
  private loading = false;
  private key = '';
  constructor(
    readonly cell: HTMLElement,
    private project: string
  ) {}
  /** Whether the details have been read once; failed or unread details retry on the next refresh. */
  get loaded() {
    return !!this.key;
  }

  /** The open notes and what each edition still has pending, from the row's summary; each part only when there is
   * some. The editions' part shows only where the ledger has folded its open notes and processing columns away
   * (projects.css), so the details never repeat a column on screen. */
  static review(container: HTMLElement, summary: Summary) {
    const content = JSON.stringify([
      summary.editions.map(e => [e.name, e.target_language, e.counts]),
      summary.overview.open_threads,
      summary.overview.assignments
    ]);
    if (container.dataset.content === content) return;
    container.dataset.content = content;
    const notes = openNotes(summary.overview.open_threads, summary.overview.assignments);
    const pending = summary.editions
      .map(e => [e, editionCounts(e.counts)] as const)
      .filter(([, counts]) => counts);
    container.replaceChildren(...(notes ? [el('p', 'projects-notes', notes)] : []));
    if (pending.length) {
      const folded = el('div', 'projects-folded');
      for (const [e, counts] of pending)
        folded.append(el('h4', '', `${e.name} · ${e.target_language}`), el('p', 'muted', counts));
      container.append(folded);
    }
  }

  /** The row's numbers changed: shown details follow, unless someone is reading or using them. */
  summarised(summary: Summary) {
    const review = this.cell.querySelector<HTMLElement>('.projects-review');
    if (review && !interacting(this.cell)) LibraryDetails.review(review, summary);
  }

  async load(summary: Summary, refresh = false, background = false) {
    const id = this.project,
      cell = this.cell;
    if (background && (this.loading || interacting(cell))) return;
    const ticket = ++this.ticket;
    this.loading = true;
    cell.setAttribute('aria-busy', 'true');
    const policyEditions = summary.editions;
    if (!refresh) this.key = '';
    if (!refresh || !this.key) cell.replaceChildren(el('p', 'muted', 'Loading project details…'));
    try {
      const [detail, contexts] = await Promise.all([
        api<ProjectDetail>(`/projects/${id}`),
        Promise.all(
          policyEditions.map(e =>
            api<{effective: {collections: {name: string; revision: number}[]}}>(
              `/editions/${e.translation_edition_id}/policy-context?summary=true`
            )
          )
        )
      ]);
      if (!cell.isConnected || cell.closest('[hidden]') || ticket !== this.ticket) return;
      // Check again after reading: focus or selection may have moved while requests were pending.
      if (background && interacting(cell)) return;
      cell.querySelector('.projects-detail-error')?.remove();
      const key = JSON.stringify([detail, contexts]);
      if (refresh && key === this.key) return;
      const columns = el('div', 'projects-details');
      const project = detail.project,
        settings = el('section');
      settings.append(el('h3', '', 'Project settings'));
      const source = detail.source_editions.find(
        s => s.source_edition_id === project.selected_source_edition_id
      );
      settings.append(el('p', '', `Source: ${source?.name ?? 'Unavailable'}`));
      if (project.author) settings.append(el('p', '', `Author: ${project.author}`));
      if (project.description) settings.append(el('p', '', project.description));
      const mode = project.processing?.mode ?? 'segment';
      settings.append(
        el(
          'p',
          '',
          `Processing: ${mode === 'batch' ? 'Batch · ' + project.processing!.batch_size + ' passages' : mode === 'whole' ? 'Whole text' : 'Passage by passage'}`
        )
      );
      settings.append(
        el(
          'p',
          '',
          pipelineStages.map(([key, title]) => `${title}: ${detail.pipeline[key] ? 'on' : 'off'}`).join(' · ')
        )
      );
      if (project.auto_fix?.enabled)
        settings.append(el('p', '', `Auto-fix: up to ${project.auto_fix.rounds} rounds`));
      const editions = el('section', 'projects-editions');
      editions.append(el('h3', '', 'Glossary & guidelines'));
      contexts.forEach((context, index) => {
        editions.append(
          el('h4', '', policyEditions[index].name),
          el(
            'p',
            'muted',
            context.effective.collections.map(p => `${p.name} · revision ${p.revision}`).join(' · ') ||
              'None in use'
          )
        );
      });
      const review = el('div', 'projects-review');
      LibraryDetails.review(review, summary);
      editions.append(review);
      columns.append(settings, editions);
      cell.replaceChildren(columns);
      this.key = key;
    } catch (error) {
      if (!cell.isConnected || ticket !== this.ticket) return;
      if (background && interacting(cell)) return;
      const message = el('div', 'projects-detail-error');
      message.setAttribute('role', 'alert');
      message.append(
        el('p', '', `Could not load details. ${error instanceof Error ? error.message : ''}`),
        button('Retry details', () => this.load(summary), 'quiet')
      );
      cell.querySelector('.projects-detail-error')?.remove();
      if (!this.key) cell.replaceChildren();
      cell.append(message);
    } finally {
      if (ticket === this.ticket) {
        this.loading = false;
        cell.removeAttribute('aria-busy');
      }
    }
  }
}
