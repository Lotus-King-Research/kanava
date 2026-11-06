import {api, ApiError, button, dialog, el, field, notify, operation, select} from './client';
import {stamped} from './dates';
import type {Appearance} from './appearance';
import type {Edition, ProjectDetail} from './types';

type ExportTask = {task_id: string; state: string; entity_version: number; title: string; formats: string[]; publication_id: string | null; error: string | null; attempts: number};
type Format = 'html' | 'pdf' | 'docx' | 'text' | 'markdown';
type Layout = 'target' | 'target_phonetics' | 'target_phonetics_source' | 'source' | 'target_source';
type Finding = {code: string; path: string; message: string};
type Snapshot = {publication_id: string; created_at: string; outputs: {format: Format; byte_count: number; content_ref: string}[]};
type History = {snapshot: Snapshot; document: {document_id: string; title: string; source_name: string; edition_name: string | null; layout: Layout; mode: 'draft' | 'final'; created_at: string}; unit_count: number; ready_count: number; annotation_count: number; diagnostics: Finding[]};
const layouts: Record<Layout, string> = {target: 'Translation', target_phonetics: 'Translation + KVP transliteration', target_phonetics_source: 'Translation + KVP transliteration + Tibetan', source: 'Tibetan', target_source: 'Translation + Tibetan'};
const formats: Record<Format, string> = {pdf: 'PDF', docx: 'Word', html: 'HTML', text: 'Text', markdown: 'Markdown'};

export class Publications {
  /** The Publish dialog, once open: the bar marks Publish as the current mode until it closes. */
  modal!: HTMLDialogElement; private sought = new Set<string>(); private history = el('div', 'publication-history'); private result = el('section', 'publication-result');
  private frame = el('iframe', 'publication-preview'); private status = el('p', 'muted'); private findings = el('div'); private pending = false;
  private taskCursor = 0;
  private taskList = el('div', 'publication-tasks'); private previewLabel = el('p', 'muted'); private previewEpoch = 0;
  private controls = el('fieldset', 'publication-controls'); private selected: string | null = null;
  constructor(private project: ProjectDetail, private current: Edition, private flush: () => Promise<void>, private appearance: Appearance) {}

  async open() {
    this.modal = dialog('Publish', true); this.modal.classList.add('publication-workspace');
    const grid = el('div', 'publication-grid'); const left = el('section', 'publication-options'); const right = el('section', 'publication-output');
    this.status.setAttribute('role', 'status'); this.findings.setAttribute('role', 'alert');
    const source = select(this.project.source_editions.map(s => ({label: s.name, value: s.source_edition_id})), this.current.source_edition_id);
    const edition = select([], this.current.translation_edition_id);
    const layout = select(Object.entries(layouts).map(([value, label]) => ({value, label})), 'target_source');
    const mode = select([{value: 'draft', label: 'Draft'}, {value: 'final', label: 'Final · reviewed'}], 'draft');
    const editions = () => {
      const previous = edition.value || this.current.translation_edition_id; edition.replaceChildren();
      for (const item of this.project.editions.filter(e => e.source_edition_id === source.value)) { const option = el('option', '', `${item.name} · ${item.target_language}`); option.value = item.translation_edition_id; edition.append(option); }
      if ([...edition.options].some(o => o.value === previous)) edition.value = previous;
      edition.disabled = layout.value === 'source';
    };
    source.onchange = editions; editions();
    layout.onchange = () => { edition.disabled = layout.value === 'source'; };
    this.controls.append(field('Source edition', source), field('Translation edition', edition), field('Layout', layout), field('Publication status', mode, 'A final publication needs every passage marked Ready under the current glossary and guidelines, with its text and transliteration complete.'));
    const notes = el('fieldset', 'publication-checks'); notes.append(el('legend', '', 'Include notes'));
    for (const [value, label] of [['research', 'Research references'], ['editorial', 'Editorial comments'], ['pedurma', 'Pedurma apparatus']]) {
      const check = el('input'); check.type = 'checkbox'; check.value = value; const row = el('label'); row.append(check, document.createTextNode(label)); notes.append(row);
    }
    const output = el('fieldset', 'publication-checks'); output.append(el('legend', '', 'Files'));
    for (const [value, label] of Object.entries(formats)) { const check = el('input'); check.type = 'checkbox'; check.value = value; check.checked = true; check.disabled = value === 'html'; const row = el('label'); row.append(check, document.createTextNode(label)); output.append(row); }
    const create = button('Create publication', async () => {
      if (this.pending) return;
      this.previewEpoch++; this.pending = true; this.controls.disabled = true; this.findings.replaceChildren(); this.status.textContent = 'Saving current text and typography…'; this.modal.setAttribute('aria-busy', 'true');
      const request = {source_edition_id: source.value, translation_edition_id: layout.value === 'source' ? null : edition.value, layout: layout.value, mode: mode.value,
        annotation_types: [...notes.querySelectorAll<HTMLInputElement>('input:checked')].map(n => n.value)};
      try {
        await this.flush(); this.status.textContent = 'Capturing the complete text…';
        const document = await api<{document_id: string}>(`/projects/${this.project.project.project_id}/publication-documents`, 'POST', request);
        const selectedFormats = [...output.querySelectorAll<HTMLInputElement>('input:checked')].map(n => n.value);
        this.status.textContent = 'Preparing publication files… Completed files remain in history if you close this window.';
        let task = await api<ExportTask>(`/projects/${this.project.project.project_id}/publication-tasks`, 'POST', {operation_id: operation(), render: {document_id: document.document_id, formats: selectedFormats}});
        await this.loadTasks();
        while (this.modal.isConnected && ['queued', 'running'].includes(task.state)) {
          await new Promise(resolve => setTimeout(resolve, 200));
          task = await api<ExportTask>(`/publication-tasks/${task.task_id}`);
        }
        if (!this.modal.isConnected) return;
        if (task.state !== 'completed') throw new Error(task.error ?? `Publication ${task.state}. You can retry it.`);
        this.selected = task.publication_id; await this.refresh(); this.status.textContent = 'Publication saved.';
        if (!this.modal.isConnected) notify('Publication files are ready in Publish history.');
      } catch (error) {
        this.status.textContent = error instanceof Error ? error.message : 'Publication could not finish.';
        if (error instanceof ApiError) this.renderFindings(this.findings, error.diagnostics as Finding[]);
        if (!this.modal.isConnected) notify(this.status.textContent!, true);
      } finally { this.pending = false; this.controls.disabled = false; edition.disabled = layout.value === 'source'; this.modal.removeAttribute('aria-busy'); }
    }, 'primary');
    let previewTimer: number | undefined;
    const liveStatus = el('p', 'muted publication-live-status'), liveNavigation = el('div', 'panel-actions');
    const preview = async (start = 0) => {
      clearTimeout(previewTimer);
      if (this.pending || !this.modal.isConnected) return;
      const ticket = ++this.previewEpoch;
      const request = {source_edition_id: source.value, translation_edition_id: layout.value === 'source' ? null : edition.value,
        layout: layout.value, mode: mode.value, annotation_types: [...notes.querySelectorAll<HTMLInputElement>('input:checked')].map(n => n.value)};
      liveStatus.textContent = 'Preparing an unsaved preview…';
      try {
        await this.flush();
        const result = await api<{html: string; total_units: number; shown_units: number; next_start: number | null; diagnostics: Finding[]}>(`/projects/${this.project.project.project_id}/publication-preview?start=${start}&limit=30`, 'POST', request);
        if (ticket !== this.previewEpoch || this.pending || !this.modal.isConnected) return;
        this.frame.removeAttribute('src'); this.frame.srcdoc = result.html; this.frame.hidden = false;
        this.result.replaceChildren(el('h3', '', `${request.mode === 'final' ? 'Final' : 'Draft'} preview · ${layouts[request.layout as Layout]}`));
        const details = el('div'); this.renderFindings(details, result.diagnostics); this.result.append(details);
        this.previewLabel.textContent = `Unsaved ${request.mode} preview · passages ${start + 1}–${start + result.shown_units} of ${result.total_units}. Create a publication to save files; final publication requires all checks to pass.`;
        liveStatus.textContent = `Preview ready · ${result.diagnostics.length} checks on this page · nothing saved yet.`;
        liveNavigation.replaceChildren();
        if (start) liveNavigation.append(button('Previous preview passages', () => preview(Math.max(0, start - 30)), 'quiet'));
        if (result.next_start !== null) liveNavigation.append(button('Next preview passages', () => preview(result.next_start!), 'quiet'));
      } catch (error) {if (ticket === this.previewEpoch) liveStatus.textContent = error instanceof Error ? error.message : 'Preview failed.';}
    };
    const schedulePreview = () => {clearTimeout(previewTimer); previewTimer = window.setTimeout(() => void preview(), 300);};
    for (const control of [source, edition, layout, mode, notes]) control.addEventListener('change', schedulePreview);
    const typography = button('Publication typography', async () => { const modal = dialog('Publication typography', true); const content = el('div'); modal.append(content); modal.addEventListener('close', schedulePreview); await this.appearance.publicationPanel(content); }, 'quiet');
    this.controls.append(notes, output, el('small', 'muted', 'Typography changes apply to the next publication.'), typography, button('Preview without saving', () => preview(), 'quiet'), liveStatus, liveNavigation, create);
    left.append(this.controls, this.status, this.findings, el('h3', '', 'Export tasks'), this.taskList, el('h3', '', 'Saved publications'), this.history);
    this.frame.title = 'Publication preview'; this.frame.sandbox.add('allow-same-origin'); this.frame.hidden = true;
    this.result.append(el('p', 'muted', 'Choose a layout and create a publication to preview the complete text.'));
    right.append(this.result, this.previewLabel, this.frame); grid.append(left, right); this.modal.append(grid);
    try { await this.refresh(); await this.loadTasks(); if (!this.selected && this.previewEpoch === 0) schedulePreview(); } catch (error) { this.status.textContent = error instanceof Error ? error.message : 'History is unavailable.'; }
    const poll = window.setInterval(() => {if (this.modal.isConnected) void this.loadTasks(this.taskCursor).catch(() => {});}, 1000);
    this.modal.addEventListener('close', () => {clearInterval(poll); clearTimeout(previewTimer); this.previewEpoch++;});
  }

  private async loadTasks(before = 0) {
    this.taskCursor = before;
    const page = await api<{items: ExportTask[]; next_before: number | null}>(`/projects/${this.project.project.project_id}/publication-tasks?before=${before}`);
    if (!this.modal.isConnected) return;
    // A finished export appears in the saved publications on its own (C5).
    const known = new Set([...this.history.querySelectorAll<HTMLElement>('[data-publication]')].map(node => node.dataset.publication));
    const finished = page.items.flatMap(task => task.publication_id && !known.has(task.publication_id) && !this.sought.has(task.publication_id) ? [task.publication_id] : []);
    if (finished.length) { finished.forEach(id => this.sought.add(id)); void this.refresh().catch(() => {}); }
    this.taskList.replaceChildren();
    for (const task of page.items) {
      const card = el('section', 'completion-card'); card.append(el('p', '', `${task.state} · ${task.formats.join(', ')} · attempt ${task.attempts}`));
      if (task.error) card.append(el('p', 'finding', task.error));
      if (['queued', 'running', 'paused'].includes(task.state)) card.append(button('Cancel export', async () => {
        await api(`/publication-tasks/${task.task_id}/control`, 'POST', {operation_id: operation(), expected_version: task.entity_version, action: 'cancel'}); await this.loadTasks(before);
      }, 'quiet'));
      if (['failed', 'cancelled', 'paused'].includes(task.state)) card.append(button('Retry export', async () => {
        await api(`/publication-tasks/${task.task_id}/control`, 'POST', {operation_id: operation(), expected_version: task.entity_version, action: 'retry'}); await this.loadTasks(before);
      }, 'quiet'));
      if (task.publication_id) card.append(button('Open saved export', async () => {this.selected = task.publication_id; await this.refresh();}, 'quiet'));
      this.taskList.append(card);
    }
    if (before) this.taskList.append(button('Newest export tasks', () => this.loadTasks(), 'quiet'));
    if (page.next_before !== null) this.taskList.append(button('Older export tasks', () => this.loadTasks(page.next_before!), 'quiet'));
    if (!page.items.length) this.taskList.append(el('p', 'muted', 'No export tasks.'));
  }

  private renderFindings(container: HTMLElement, diagnostics: Finding[]) {
    container.replaceChildren(); if (!diagnostics.length) return;
    const list = el('ul', 'publication-findings');
    for (const item of diagnostics.slice(0, 100)) list.append(el('li', '', `${item.path ? item.path + ' · ' : ''}${item.message}`));
    const details = el('details'); details.append(el('summary', '', `${diagnostics.length} checks need attention`), list);
    if (diagnostics.length > 100) details.append(el('p', 'muted', 'Showing the first 100 checks. The publication keeps the full list.'));
    container.append(details);
  }

  private async refresh() {
    const rows = await api<History[]>(`/projects/${this.project.project.project_id}/publication-history`); this.history.replaceChildren();
    if (!rows.length) this.history.append(el('p', 'muted', 'No publications yet.'));
    for (const row of rows) {
      const item = button('', () => this.show(row), 'publication-history-item quiet'); item.dataset.publication = row.snapshot.publication_id;
      item.append(el('strong', '', `${row.document.mode === 'final' ? 'Final' : 'Draft'} · ${row.document.edition_name || row.document.source_name}`), el('span', '', layouts[row.document.layout]), stamped(el('small', 'muted'), row.snapshot.created_at));
      this.history.append(item);
    }
    const chosen = rows.find(r => r.snapshot.publication_id === this.selected) ?? rows[0]; if (chosen) this.show(chosen);
  }

  private show(row: History) {
    this.previewEpoch++; this.frame.removeAttribute('srcdoc'); this.previewLabel.textContent = 'Saved publication · its text, typography and fonts are fixed.';
    this.selected = row.snapshot.publication_id;
    for (const button of this.history.querySelectorAll<HTMLButtonElement>('button')) { const selected = button.dataset.publication === this.selected; button.classList.toggle('selected', selected); button.setAttribute('aria-pressed', String(selected)); }
    this.result.replaceChildren(); const title = el('h3', '', `${row.document.mode === 'final' ? 'Final' : 'Draft'} · ${layouts[row.document.layout]}`);
    this.result.append(title, stamped(el('p', 'muted', `${row.document.edition_name || row.document.source_name} · ${row.unit_count} passages · ${row.annotation_count} notes · `), row.snapshot.created_at));
    const links = el('nav', 'publication-downloads'); links.setAttribute('aria-label', 'Download publication');
    for (const output of row.snapshot.outputs) { const link = el('a', 'publication-download', formats[output.format]); link.href = `/api/publications/${row.snapshot.publication_id}/outputs/${output.format}`; link.download = ''; link.title = `${formats[output.format]} · ${Math.ceil(output.byte_count / 1024)} KB`; links.append(link); }
    this.result.append(links); const details = el('div'); this.renderFindings(details, row.diagnostics); this.result.append(details);
    const hasPreview = row.snapshot.outputs.some(o => o.format === 'html'); this.frame.hidden = !hasPreview;
    if (hasPreview) this.frame.src = `/api/publications/${row.snapshot.publication_id}/preview`;
    else this.result.append(el('p', 'muted', 'This saved publication has no HTML preview. Its files remain available above.'));
  }
}
