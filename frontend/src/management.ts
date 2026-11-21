import {api, button, clientId, dialog, dialogActions, el, field, input, notify, operation, select} from './client';
import {autosave} from './autosave';
import {mountDictionaryAccess} from './dictionary_access';
import {autoFixControls, processingControls} from './processing_controls';
import type {Edition, Project, ProjectDetail} from './types';
/** An edition's purpose, as the translator says it. */
const purposes: Record<string, string> = {readable: 'readable translation', close: 'word-for-word translation', custom: 'own purpose'};
interface ManagedEdition extends Edition {archived: boolean; entity_version: number}
interface Summary {edition: ManagedEdition; content_hash: string; accepted: number; drafts: number}
interface Host {
  /** The project was archived or restored, or an edition was added, archived or duplicated: show what should be open now. */
  changed(projectId: string, archived?: boolean): Promise<void>;
  /** A title, author, description or edition name changed: show the new names. */
  renamed(projectId: string): Promise<void>;
}

/** One project's settings, shown in the work area: its names and processing, its editions, and archiving. */
export class ProjectSettings {
  constructor(private root: HTMLElement, private detail: ProjectDetail, private host: Host) {}
  async mount() {
    const detail = this.detail, project = detail.project, root = this.root;
    root.classList.add('project-settings'); root.replaceChildren();
    if (project.archived) {
      const notice = el('section', 'settings-notice');
      notice.append(el('p', '', 'Archived. Hidden from the Library until restored.'), button('Restore project', () => this.archive(false), 'primary'));
      root.append(notice);
    }
    const card = el('section', 'settings-section'); card.dataset.project = project.project_id;
    const title = input(project.title), author = input(project.author), description = input(project.description);
    const processing = processingControls(project.processing, 'Applies to new processing runs.');
    const autoFix = autoFixControls(project.auto_fix);
    autosave([title, author, description, ...processing.fields, ...autoFix.fields], async () => {
      const saved = await api<Project>(`/projects/${project.project_id}/management`, 'PATCH', {operation_id: operation(), expected_version: project.entity_version, title: title.value, author: author.value, description: description.value, archived: project.archived, processing: processing.value(), auto_fix: autoFix.value()});
      Object.assign(project, {title: saved.title, author: saved.author, description: saved.description, processing: saved.processing, auto_fix: saved.auto_fix, entity_version: saved.entity_version});
      await this.host.renamed(project.project_id);
    }, {valid: () => !!title.value.trim(), invalid: 'a project needs a title.', within: root});
    card.append(el('h3', 'settings-heading', 'Project'), el('p', 'muted settings-lead', 'Changes save as you type.'), field('Title', title), field('Author', author), field('Description', description), processing.container, autoFix.container);
    root.append(card);
    await mountDictionaryAccess(card, project.project_id);
    const editions = el('section', 'settings-section');
    editions.append(el('h3', 'settings-heading', 'Translation editions'));
    for (const edition of detail.editions as ManagedEdition[]) {
      const item = el('article', 'settings-item'), name = input(edition.name), heading = el('h4', '', edition.name);
      autosave([name], async () => {
        const saved = await api<ManagedEdition>(`/editions/${edition.translation_edition_id}`, 'PATCH', {operation_id: operation(), expected_version: edition.entity_version, name: name.value, archived: edition.archived});
        edition.name = saved.name; edition.entity_version = saved.entity_version; heading.textContent = saved.name;
        await this.host.renamed(project.project_id);
      }, {valid: () => !!name.value.trim(), invalid: 'an edition needs a name.', within: root});
      const actions = el('div', 'settings-actions');
      actions.append(button(edition.archived ? 'Restore edition' : 'Archive edition', async () => {
        const confirm = dialog(edition.archived ? 'Restore this edition?' : 'Archive this edition?');
        confirm.append(el('p', '', edition.name), dialogActions(button(edition.archived ? 'Restore edition' : 'Archive edition', async () => {
          await api(`/editions/${edition.translation_edition_id}`, 'PATCH', {operation_id: operation(), expected_version: edition.entity_version, name: edition.name, archived: !edition.archived});
          confirm.close(); await this.host.changed(project.project_id);
        }, 'primary')));
      }, 'quiet'), button('Duplicate edition…', () => this.duplicate(edition), 'quiet'));
      item.append(heading, field('Edition name', name), el('p', 'muted', `${edition.target_language} · ${purposes[edition.purpose] ?? edition.purpose}${edition.archived ? ' · archived' : ''}`), actions);
      editions.append(item);
    }
    editions.append(button('Add target language…', () => this.language(), 'quiet settings-add'));
    root.append(editions);
    if (!project.archived) {
      const archive = el('section', 'settings-section');
      archive.append(el('h3', 'settings-heading', 'Archive'), el('p', 'muted settings-lead', 'Archived projects are hidden from the Library and can be restored from its table.'), button('Archive project…', () => this.archive(true), 'quiet'));
      root.append(archive);
    }
  }
  private archive(archived: boolean) {
    const project = this.detail.project, confirmation = dialog(archived ? 'Archive this project?' : 'Restore this project?');
    confirmation.append(el('p', '', project.title), dialogActions(button(archived ? 'Archive project' : 'Restore project', async () => {
      await api(`/projects/${project.project_id}/management`, 'PATCH', {operation_id: operation(), expected_version: project.entity_version, title: project.title, author: project.author, description: project.description, archived});
      confirmation.close(); await this.host.changed(project.project_id, archived);
    }, 'primary')));
  }
  private async duplicate(edition: ManagedEdition) {
    const summary = await api<Summary>(`/editions/${edition.translation_edition_id}/summary`), modal = dialog('Duplicate translation edition');
    const name = input(edition.name + ' copy'), mode = select([{value: 'drafts', label: 'Copy current text into independent drafts'}, {value: 'blank', label: 'Create a blank edition'}], 'drafts');
    modal.append(field('New edition name', name), field('Initial content', mode), el('p', 'muted', `${summary.accepted} accepted passages; ${summary.drafts} current drafts. Copied text starts as drafts and requires alignment and review.`),
      dialogActions(button('Create independent edition', async () => {
        const result = await api<{copied_drafts: number}>(`/editions/${edition.translation_edition_id}/duplicate`, 'POST', {operation_id: operation(), client_id: clientId, expected_version: summary.edition.entity_version, expected_content_hash: summary.content_hash, name: name.value, mode: mode.value});
        notify(`${result.copied_drafts} drafts created.`); modal.close(); await this.host.changed(edition.project_id);
      }, 'primary')));
  }
  private language() {
    const project = this.detail, sources = project.source_editions.filter(s => !s.archived), modal = dialog('Add target language');
    const language = input('', 'fr, de, zh…'), source = select(sources.map(s => ({value: s.source_edition_id, label: s.name})), project.project.selected_source_edition_id);
    modal.append(field('Language tag', language), field('Source edition', source), el('p', 'muted', 'Creates Word and Readable editions and queues translation for the selected source.'),
      dialogActions(button('Create language editions', async () => {
        const selected = sources.find(s => s.source_edition_id === source.value)!;
        await api(`/projects/${project.project.project_id}/languages`, 'POST', {operation_id: operation(), language: language.value, source_edition_id: source.value, expected_text_version_id: selected.active_text_version_id});
        modal.close(); await this.host.changed(project.project.project_id);
      }, 'primary')));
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
