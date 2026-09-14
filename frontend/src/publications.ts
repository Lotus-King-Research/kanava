import {api, ApiError, button, dialog, el, field, notify, operation, select} from './client';
import type {Appearance} from './appearance';
import type {Edition, ProjectDetail} from './types';

type Format = 'html' | 'pdf' | 'docx' | 'text' | 'markdown';
type Layout = 'target' | 'target_phonetics' | 'target_phonetics_source' | 'source' | 'target_source';
type Finding = {code: string; path: string; message: string};
type Snapshot = {publication_id: string; created_at: string; outputs: {format: Format; byte_count: number; content_ref: string}[]};
type History = {snapshot: Snapshot; document: {document_id: string; title: string; source_name: string; edition_name: string | null; layout: Layout; mode: 'draft' | 'final'; created_at: string}; unit_count: number; ready_count: number; annotation_count: number; diagnostics: Finding[]};
const layouts: Record<Layout, string> = {target: 'Translation', target_phonetics: 'Translation + KVP transliteration', target_phonetics_source: 'Translation + KVP transliteration + Tibetan', source: 'Tibetan', target_source: 'Translation + Tibetan'};
const formats: Record<Format, string> = {pdf: 'PDF', docx: 'Word', html: 'HTML', text: 'Text', markdown: 'Markdown'};

export class Publications {
  private modal!: HTMLDialogElement; private history = el('div', 'publication-history'); private result = el('section', 'publication-result');
  private frame = el('iframe', 'publication-preview'); private status = el('p', 'muted'); private findings = el('div'); private pending = false;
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
    this.controls.append(field('Source edition', source), field('Translation edition', edition), field('Layout', layout), field('Publication status', mode, 'Final translations require human review, current policies, and resolved text and transliteration.'));
    const notes = el('fieldset', 'publication-checks'); notes.append(el('legend', '', 'Include notes'));
    for (const [value, label] of [['research', 'Research references'], ['editorial', 'Editorial comments'], ['pedurma', 'Pedurma apparatus']]) {
      const check = el('input'); check.type = 'checkbox'; check.value = value; const row = el('label'); row.append(check, document.createTextNode(label)); notes.append(row);
    }
    const output = el('fieldset', 'publication-checks'); output.append(el('legend', '', 'Files'));
    for (const [value, label] of Object.entries(formats)) { const check = el('input'); check.type = 'checkbox'; check.value = value; check.checked = true; check.disabled = value === 'html'; const row = el('label'); row.append(check, document.createTextNode(label)); output.append(row); }
    const create = button('Create publication', async () => {
      if (this.pending) return;
      this.pending = true; this.controls.disabled = true; this.findings.replaceChildren(); this.status.textContent = 'Saving current text and typography…'; this.modal.setAttribute('aria-busy', 'true');
      const request = {source_edition_id: source.value, translation_edition_id: layout.value === 'source' ? null : edition.value, layout: layout.value, mode: mode.value,
        annotation_types: [...notes.querySelectorAll<HTMLInputElement>('input:checked')].map(n => n.value)};
      try {
        await this.flush(); this.status.textContent = 'Capturing the complete text…';
        const document = await api<{document_id: string}>(`/projects/${this.project.project.project_id}/publication-documents`, 'POST', request);
        const selectedFormats = [...output.querySelectorAll<HTMLInputElement>('input:checked')].map(n => n.value);
        this.status.textContent = 'Preparing publication files… Completed files remain in history if you close this window.';
        const snapshot = await api<Snapshot>(`/projects/${this.project.project.project_id}/publications`, 'POST', {document_id: document.document_id, formats: selectedFormats}, operation());
        this.selected = snapshot.publication_id; await this.refresh(); this.status.textContent = 'Publication saved.';
        if (!this.modal.isConnected) notify('Publication files are ready in Publish history.');
      } catch (error) {
        this.status.textContent = error instanceof Error ? error.message : 'Publication could not finish.';
        if (error instanceof ApiError) this.renderFindings(this.findings, error.diagnostics as Finding[]);
        if (!this.modal.isConnected) notify(this.status.textContent!, true);
      } finally { this.pending = false; this.controls.disabled = false; edition.disabled = layout.value === 'source'; this.modal.removeAttribute('aria-busy'); }
    }, 'primary');
    const typography = button('Publication typography', async () => { const modal = dialog('Publication typography', true); const content = el('div'); modal.append(content); await this.appearance.publicationPanel(content); }, 'quiet');
    this.controls.append(notes, output, el('small', 'muted', 'HTML is retained for the preview. Typography changes apply to the next publication.'), typography, create);
    left.append(this.controls, this.status, this.findings, el('h3', '', 'Saved publications'), button('Refresh history', () => this.refresh(), 'quiet'), this.history);
    this.frame.title = 'Publication preview'; this.frame.sandbox.add('allow-same-origin'); this.frame.hidden = true;
    this.result.append(el('p', 'muted', 'Choose a layout and create a publication to preview the complete text.'));
    right.append(this.result, this.frame); grid.append(left, right); this.modal.append(grid);
    try { await this.refresh(); } catch (error) { this.status.textContent = error instanceof Error ? error.message : 'History is unavailable.'; }
  }

  private renderFindings(container: HTMLElement, diagnostics: Finding[]) {
    container.replaceChildren(); if (!diagnostics.length) return;
    const list = el('ul', 'publication-findings');
    for (const item of diagnostics.slice(0, 100)) list.append(el('li', '', `${item.path ? item.path + ' · ' : ''}${item.message}`));
    const details = el('details'); details.append(el('summary', '', `${diagnostics.length} checks need attention`), list);
    if (diagnostics.length > 100) details.append(el('p', 'muted', 'Showing the first 100 checks. The publication retains the full list.'));
    container.append(details);
  }

  private async refresh() {
    const rows = await api<History[]>(`/projects/${this.project.project.project_id}/publication-history`); this.history.replaceChildren();
    if (!rows.length) this.history.append(el('p', 'muted', 'No publications yet.'));
    for (const row of rows) {
      const item = button('', () => this.show(row), 'publication-history-item quiet'); item.dataset.publication = row.snapshot.publication_id;
      item.append(el('strong', '', `${row.document.mode === 'final' ? 'Final' : 'Draft'} · ${row.document.edition_name || row.document.source_name}`), el('span', '', layouts[row.document.layout]), el('small', 'muted', new Date(row.snapshot.created_at).toLocaleString()));
      this.history.append(item);
    }
    const chosen = rows.find(r => r.snapshot.publication_id === this.selected) ?? rows[0]; if (chosen) this.show(chosen);
  }

  private show(row: History) {
    this.selected = row.snapshot.publication_id;
    for (const button of this.history.querySelectorAll<HTMLButtonElement>('button')) { const selected = button.dataset.publication === this.selected; button.classList.toggle('selected', selected); button.setAttribute('aria-pressed', String(selected)); }
    this.result.replaceChildren(); const title = el('h3', '', `${row.document.mode === 'final' ? 'Final' : 'Draft'} · ${layouts[row.document.layout]}`);
    this.result.append(title, el('p', 'muted', `${row.document.edition_name || row.document.source_name} · ${row.unit_count} passages · ${row.annotation_count} notes · ${new Date(row.snapshot.created_at).toLocaleString()}`));
    const links = el('nav', 'publication-downloads'); links.setAttribute('aria-label', 'Download publication');
    for (const output of row.snapshot.outputs) { const link = el('a', 'publication-download', formats[output.format]); link.href = `/api/publications/${row.snapshot.publication_id}/outputs/${output.format}`; link.download = ''; link.title = `${formats[output.format]} · ${Math.ceil(output.byte_count / 1024)} KB`; links.append(link); }
    this.result.append(links); const details = el('div'); this.renderFindings(details, row.diagnostics); this.result.append(details);
    const hasPreview = row.snapshot.outputs.some(o => o.format === 'html'); this.frame.hidden = !hasPreview;
    if (hasPreview) this.frame.src = `/api/publications/${row.snapshot.publication_id}/preview`;
    else this.result.append(el('p', 'muted', 'This saved publication has no HTML preview. Its files remain available above.'));
  }
}
