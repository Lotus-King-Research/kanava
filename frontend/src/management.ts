import {api, button, clientId, dialog, el, field, input, notify, operation, select} from './client';
import {autosave} from './autosave';
import {mountDictionaryAccess} from './dictionary_access';
import {autoFixControls, processingControls} from './processing_controls';
import type {Edition, Project, ProjectDetail} from './types';
/** An edition's purpose, as the translator says it. */
const purposes: Record<string, string> = {readable: 'readable translation', close: 'word-for-word translation', custom: 'own purpose'};
interface ManagedEdition extends Edition {archived: boolean; entity_version: number}
interface Summary {edition: ManagedEdition; content_hash: string; accepted: number; drafts: number}
interface Host {
  /** A text was archived, restored, duplicated or given a language: open what should be open now. */
  refresh(projectId?: string): Promise<void>;
  /** A title, author, description or edition name changed: show the new names. */
  renamed(projectId: string): Promise<void>;
}

export class ManagementDialog {
  constructor(private project: ProjectDetail | null, private host: Host) {}
  async open() {
    const modal = dialog('Projects and editions', true), list = el('div');
    modal.append(el('p', 'muted', 'Names autosave. Archived items are hidden from the Library and can be restored.'), list);
    const current = this.project?.project.project_id ?? null;
    // The open text first, then the others, then the archived.
    const projects = (await api<Project[]>('/projects')).sort((a, b) => Number(b.project_id === current) - Number(a.project_id === current) || Number(a.archived) - Number(b.archived));
    for (const project of projects) {
      const card = el('section', 'completion-card'); const title = input(project.title), author = input(project.author), description = input(project.description);
      card.dataset.project = project.project_id; if (project.project_id === current) card.setAttribute('aria-current', 'true');
      const processing = processingControls(project.processing, 'Applies to new processing runs.');
      const autoFix = autoFixControls(project.auto_fix);
      autosave([title, author, description, ...processing.fields, ...autoFix.fields], async () => {
        const saved = await api<Project>(`/projects/${project.project_id}/management`, 'PATCH', {operation_id: operation(), expected_version: project.entity_version, title: title.value, author: author.value, description: description.value, archived: project.archived, processing: processing.value(), auto_fix: autoFix.value()});
        Object.assign(project, {title: saved.title, author: saved.author, description: saved.description, processing: saved.processing, auto_fix: saved.auto_fix, entity_version: saved.entity_version});
        await this.host.renamed(project.project_id);
      }, {valid: () => !!title.value.trim(), invalid: 'a text needs a title.', within: modal});
      card.append(field('Title', title), field('Author', author), field('Description', description), processing.container, autoFix.container,
        button(project.archived ? 'Restore text' : 'Archive text', async () => {
          const confirmation = dialog(project.archived ? 'Restore this text?' : 'Archive this text?');
          confirmation.append(el('p', '', project.title), button(project.archived ? 'Restore text' : 'Archive text', async () => {
            await api(`/projects/${project.project_id}/management`, 'PATCH', {operation_id: operation(), expected_version: project.entity_version, title: project.title, author: project.author, description: project.description, archived: !project.archived});
            confirmation.close(); modal.close(); await this.host.refresh(project.archived ? project.project_id : undefined);
          }, 'primary'));
        }, 'quiet')); list.append(card);
      await mountDictionaryAccess(card, project.project_id);
    }
    if (!this.project) return;
    const project = this.project;
    const editions = await api<ProjectDetail>(`/projects/${project.project.project_id}`);
    list.append(el('h3', '', 'Translation editions'));
    for (const edition of editions.editions as ManagedEdition[]) {
      const card = el('section', 'completion-card'), name = input(edition.name), heading = el('h3', '', edition.name);
      autosave([name], async () => {
        const saved = await api<ManagedEdition>(`/editions/${edition.translation_edition_id}`, 'PATCH', {operation_id: operation(), expected_version: edition.entity_version, name: name.value, archived: edition.archived});
        edition.name = saved.name; edition.entity_version = saved.entity_version; heading.textContent = saved.name;
        await this.host.renamed(project.project.project_id);
      }, {valid: () => !!name.value.trim(), invalid: 'an edition needs a name.', within: modal});
      card.append(heading, field('Edition name', name), el('p', 'muted', `${edition.target_language} · ${purposes[edition.purpose] ?? edition.purpose}${edition.archived ? ' · archived' : ''}`),
        button(edition.archived ? 'Restore edition' : 'Archive edition', async () => {
          const confirm = dialog(edition.archived ? 'Restore this edition?' : 'Archive this edition?');
          confirm.append(el('p', '', edition.name), button(edition.archived ? 'Restore edition' : 'Archive edition', async () => {
            await api(`/editions/${edition.translation_edition_id}`, 'PATCH', {operation_id: operation(), expected_version: edition.entity_version, name: edition.name, archived: !edition.archived});
            confirm.close(); modal.close(); await this.host.refresh(project.project.project_id);
          }, 'primary'));
        }, 'quiet'), button('Duplicate edition', () => this.duplicate(edition, modal), 'quiet'));
      list.append(card);
    }
    list.append(button('Add target language', () => this.language(modal), 'primary'));
  }
  private async duplicate(edition: ManagedEdition, parent: HTMLDialogElement) {
    const summary = await api<Summary>(`/editions/${edition.translation_edition_id}/summary`), modal = dialog('Duplicate translation edition');
    const name = input(edition.name + ' copy'), mode = select([{value: 'drafts', label: 'Copy current text into independent drafts'}, {value: 'blank', label: 'Create a blank edition'}], 'drafts');
    modal.append(field('New edition name', name), field('Initial content', mode), el('p', 'muted', `${summary.accepted} accepted passages; ${summary.drafts} current drafts. Copied text starts as drafts and requires alignment and review.`),
      button('Create independent edition', async () => {
        const result = await api<{copied_drafts: number}>(`/editions/${edition.translation_edition_id}/duplicate`, 'POST', {operation_id: operation(), client_id: clientId, expected_version: summary.edition.entity_version, expected_content_hash: summary.content_hash, name: name.value, mode: mode.value});
        notify(`${result.copied_drafts} drafts created.`); modal.close(); parent.close(); await this.host.refresh(edition.project_id);
      }, 'primary'));
  }
  private language(parent: HTMLDialogElement) {
    if (!this.project) return;
    const project = this.project, sources = project.source_editions.filter(s => !s.archived), modal = dialog('Add target language');
    const language = input('', 'fr, de, zh…'), source = select(sources.map(s => ({value: s.source_edition_id, label: s.name})), project.project.selected_source_edition_id);
    modal.append(field('Language tag', language), field('Source edition', source), el('p', 'muted', 'Creates Word and Readable editions and queues translation for the selected source.'),
      button('Create language editions', async () => {
        const selected = sources.find(s => s.source_edition_id === source.value)!;
        await api(`/projects/${project.project.project_id}/languages`, 'POST', {operation_id: operation(), language: language.value, source_edition_id: source.value, expected_text_version_id: selected.active_text_version_id});
        modal.close(); parent.close(); await this.host.refresh(project.project.project_id);
      }, 'primary'));
  }
}

export async function compareSource(projectId: string, versionId: string) {
  const modal = dialog('Compare Tibetan versions', true), content = el('div'), nav = el('div', 'panel-actions'); modal.append(content, nav);
  interface Entry {relation: string; parent?: {segment_id: number; source_text: string}[]; child?: {segment_id: number; source_text: string}[]; parent_text?: string; child_text?: string}
  const load = async (after = 0) => {
    const result = await api<{parent_text_version_id: string | null; entries: Entry[]; next_after: number | null}>(`/projects/${projectId}/sources/${versionId}/comparison?after=${after}`);
    content.replaceChildren(); nav.replaceChildren();
    if (!result.parent_text_version_id) {content.append(el('p', 'muted', 'Original Tibetan text.')); return;}
    content.append(el('p', 'muted', 'Earlier version on the left. Selected version on the right. Passages are paired by source lineage.'));
    for (const entry of result.entries) {
      const card = el('article', 'completion-card'), pair = el('div', 'completion-comparison');
      pair.append(el('div', 'tibetan completion-prose', entry.parent_text ?? entry.parent?.map(s => `${s.segment_id}. ${s.source_text}`).join(String.fromCharCode(10)) ?? ''), el('div', 'tibetan completion-prose', entry.child_text ?? entry.child?.map(s => `${s.segment_id}. ${s.source_text}`).join(String.fromCharCode(10)) ?? ''));
      card.append(el('p', 'eyebrow', entry.relation.replaceAll('_', ' ')), pair); content.append(card);
    }
    if (after) nav.append(button('First correspondences', () => load(), 'quiet'));
    if (result.next_after !== null) nav.append(button('More correspondences', () => load(result.next_after!), 'quiet'));
  }; await load();
}
