import {api, button, clientId, dialog, el, field, input, notify, operation, select} from './client';
import type {Edition, Project, ProjectDetail} from './types';
import './completion.css';
interface ManagedEdition extends Edition {archived: boolean; entity_version: number}
interface Summary {edition: ManagedEdition; content_hash: string; accepted: number; drafts: number}
interface Host {refresh(projectId?: string): Promise<void>}

export class ManagementDialog {
  constructor(private project: ProjectDetail | null, private host: Host) {}
  async open() {
    const modal = dialog('Projects and editions', true), list = el('div');
    modal.append(el('p', 'muted', 'Archive hides work from normal navigation. It does not delete source, drafts, history, or accepted revisions.'), list);
    const projects = await api<Project[]>('/projects');
    for (const project of projects) {
      if (this.project && project.project_id !== this.project.project.project_id && !project.archived) continue;
      const card = el('section', 'completion-card'); const title = input(project.title), author = input(project.author), description = input(project.description);
      card.append(field('Project title', title), field('Author', author), field('Description', description),
        button('Save project details', async () => {
          await api(`/projects/${project.project_id}/management`, 'PATCH', {operation_id: operation(), expected_version: project.entity_version, title: title.value, author: author.value, description: description.value, archived: project.archived});
          modal.close(); await this.host.refresh(project.project_id);
        }, 'quiet'), button(project.archived ? 'Restore project' : 'Archive project', async () => {
          const confirmation = dialog(project.archived ? 'Restore project?' : 'Archive project?');
          confirmation.append(el('p', '', project.title), button('Confirm project change', async () => {
            await api(`/projects/${project.project_id}/management`, 'PATCH', {operation_id: operation(), expected_version: project.entity_version, title: project.title, author: project.author, description: project.description, archived: !project.archived});
            confirmation.close(); modal.close(); await this.host.refresh(project.archived ? project.project_id : undefined);
          }, 'primary'));
        }, 'quiet')); list.append(card);
    }
    if (!this.project) return;
    const project = this.project;
    const editions = await api<ProjectDetail>(`/projects/${project.project.project_id}`);
    list.append(el('h3', '', 'Translation editions'));
    for (const edition of editions.editions as ManagedEdition[]) {
      const card = el('section', 'completion-card'), name = input(edition.name);
      card.append(el('h3', '', edition.name), field('Edition name', name), el('p', 'muted', `${edition.target_language} · ${edition.purpose} · ${edition.archived ? 'archived' : 'active'}`),
        button('Save edition name', async () => {
          await api(`/editions/${edition.translation_edition_id}`, 'PATCH', {operation_id: operation(), expected_version: edition.entity_version, name: name.value, archived: edition.archived});
          modal.close(); await this.host.refresh(project.project.project_id);
        }, 'quiet'), button(edition.archived ? 'Restore edition' : 'Archive edition', async () => {
          const confirm = dialog(edition.archived ? 'Restore edition?' : 'Archive edition?');
          confirm.append(el('p', '', edition.name), el('p', 'muted', 'Existing history and in-flight operations retain their exact edition identity.'), button('Confirm edition change', async () => {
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
    modal.append(field('New edition name', name), field('Initial content', mode), el('p', 'muted', `${summary.accepted} accepted passages; ${summary.drafts} current drafts. Ready marks and accepted revisions are never copied. Draft copies require fresh alignment and human review.`),
      button('Create independent edition', async () => {
        const result = await api<{copied_drafts: number}>(`/editions/${edition.translation_edition_id}/duplicate`, 'POST', {operation_id: operation(), client_id: clientId, expected_version: summary.edition.entity_version, expected_content_hash: summary.content_hash, name: name.value, mode: mode.value});
        notify(`${result.copied_drafts} independent drafts created. No Ready marks copied.`); modal.close(); parent.close(); await this.host.refresh(edition.project_id);
      }, 'primary'));
  }
  private language(parent: HTMLDialogElement) {
    if (!this.project) return;
    const project = this.project, sources = project.source_editions.filter(s => !s.archived), modal = dialog('Add target language');
    const language = input('', 'fr, de, zh…'), source = select(sources.map(s => ({value: s.source_edition_id, label: s.name})), project.project.selected_source_edition_id);
    modal.append(field('Language tag', language), field('Source edition', source), el('p', 'muted', 'Creates independent Word and Readable editions, then queues generation against this exact source.'),
      button('Create language editions', async () => {
        const selected = sources.find(s => s.source_edition_id === source.value)!;
        await api(`/projects/${project.project.project_id}/languages`, 'POST', {operation_id: operation(), language: language.value, source_edition_id: source.value, expected_text_version_id: selected.active_text_version_id});
        modal.close(); parent.close(); await this.host.refresh(project.project.project_id);
      }, 'primary'));
  }
}

export async function compareSource(projectId: string, versionId: string) {
  const modal = dialog('Compare retained source versions', true), content = el('div'), nav = el('div', 'panel-actions'); modal.append(content, nav);
  interface Entry {relation: string; parent?: {segment_id: number; source_text: string}[]; child?: {segment_id: number; source_text: string}[]; parent_text?: string; child_text?: string}
  const load = async (after = 0) => {
    const result = await api<{parent_text_version_id: string | null; entries: Entry[]; next_after: number | null}>(`/projects/${projectId}/sources/${versionId}/comparison?after=${after}`);
    content.replaceChildren(); nav.replaceChildren();
    if (!result.parent_text_version_id) {content.append(el('p', 'muted', 'This is an original source version; it has no ancestor.')); return;}
    content.append(el('p', 'muted', 'Left: retained parent source. Right: the selected version. Correspondence is provenance, not a declaration of semantic equivalence.'));
    for (const entry of result.entries) {
      const card = el('article', 'completion-card'), pair = el('div', 'completion-comparison');
      pair.append(el('div', 'tibetan completion-prose', entry.parent_text ?? entry.parent?.map(s => `${s.segment_id}. ${s.source_text}`).join(String.fromCharCode(10)) ?? ''), el('div', 'tibetan completion-prose', entry.child_text ?? entry.child?.map(s => `${s.segment_id}. ${s.source_text}`).join(String.fromCharCode(10)) ?? ''));
      card.append(el('p', 'eyebrow', entry.relation.replaceAll('_', ' ')), pair); content.append(card);
    }
    if (after) nav.append(button('First correspondences', () => load(), 'quiet'));
    if (result.next_after !== null) nav.append(button('More correspondences', () => load(result.next_after!), 'quiet'));
  }; await load();
}
