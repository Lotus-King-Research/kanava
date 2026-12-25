import type {Workbench, PlaceOptions, PlaceView} from '../main';
import {SourceEditor, type SourceDraftState} from '../source_editor';
import {api, el, operation, report} from '../client';

// Edit source: the source draft's editor over the text. Its code loads when Edit source first opens (#438).
async function sourceDraft(this: Workbench): Promise<SourceDraftState> {
  const project = this.project!,
    edition = this.edition!;
  const drafts = await api<SourceDraftState[]>(`/projects/${project.project.project_id}/source-drafts`);
  const source =
    project.source_editions.find(s => s.source_edition_id === edition.source_edition_id) ??
    project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id);
  const editing = drafts.filter(d => d.state === 'editing');
  const pending =
    editing.find(
      d =>
        source && [d.parent_source_edition_id, d.working_source_edition_id].includes(source.source_edition_id)
    ) ?? editing[0];
  if (pending) return pending;
  if (!source) throw new Error('This project has no source edition to edit.');
  return api<SourceDraftState>(`/source-editions/${source.source_edition_id}/drafts/open`, 'POST', {
    operation_id: operation(),
    base_text_version_id: source.active_text_version_id
  });
}
/** The source editor, in its place over the text. Close keeps the draft; Finish and Abandon end it. */
export async function sourcePlace(
  this: Workbench,
  body: HTMLElement,
  view: PlaceView,
  options: PlaceOptions
) {
  const project = this.project!,
    workspace = el('div', 'source-edit-workspace');
  body.replaceChildren(workspace);
  const draft = options.draft ?? (await sourceDraft.call(this));
  if (this.fullscreen !== view) return;
  const source = project.source_editions.find(s => s.source_edition_id === draft.parent_source_edition_id);
  const context = view.root.querySelector<HTMLElement>('.pane-context');
  if (context && source) context.textContent = `${project.project.title} · ${source.name}`;
  const edition =
    project.editions.find(
      e =>
        e.source_edition_id === draft.parent_source_edition_id &&
        e.text_version_id === draft.base_text_version_id
    ) ?? this.edition!;
  this.sourceEditor?.dispose();
  const editor = new SourceEditor(
    workspace,
    draft,
    edition,
    this.appearance.libraryId,
    () => endSourceEdit.call(this),
    () => this.rememberView()
  );
  this.sourceEditor = editor;
  this.rememberView();
  // The source is edited in Translate's typography, whichever mode is under it, and follows Settings while it is open.
  const typography = () => this.appearance.scope(view.root, 'editor');
  typography();
  document.addEventListener('kanava:after-appearance', typography);
  view.dispose = () => {
    document.removeEventListener('kanava:after-appearance', typography);
    void editor
      .flush()
      .catch(report)
      .finally(() => editor.dispose());
    if (this.sourceEditor === editor) {
      this.sourceEditor = null;
      this.rememberView();
    }
  };
  // Where the draft stands is the place's save line, in its header.
  if (view.save) {
    const status = editor.statusNode;
    status.classList.add('place-save');
    view.save.replaceWith(status);
    view.save = status;
  }
  await editor.mount(options.passage);
}
/** Finish or Abandon ended the source draft: the place goes, and the project opens again on the source it left. */
async function endSourceEdit(this: Workbench) {
  if (!this.project) return;
  const id = this.project.project.project_id,
    editor = this.sourceEditor,
    passage = editor?.place;
  await editor?.flush().catch(report);
  // The text under Edit source changes to the new source first, then Edit source closes over it, as Close does.
  const place = this.fullscreen?.name === 'source' ? this.fullscreen : null;
  if (place) {
    place.dispose?.();
    place.dispose = undefined;
  }
  if (this.sourceEditor === editor) {
    editor?.dispose();
    this.sourceEditor = null;
  }
  this.rememberView();
  await this.openProject(id);
  // Back where the work was, not at the top of the text.
  if (passage && this.viewport?.contains(passage)) {
    await this.viewport.jump(passage);
    if (this.view === 'editor') await this.activate(passage);
  }
  if (place && this.fullscreen === place) await this.closePlace();
}
