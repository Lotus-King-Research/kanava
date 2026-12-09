import type {Workbench, PlaceView} from '../main';
import {ThreadPane} from '../note_threads';
import {el} from '../client';

// Notes: the project's threads. Its code loads when Notes first opens (#438).
export async function notesPlace(this: Workbench, body: HTMLElement, view: PlaceView) {
  if (!this.project || !this.edition) return;
  const project = this.project.project.project_id,
    edition = this.edition,
    root = el('section', 'notes-workbench');
  body.replaceChildren(root);
  const pane = new ThreadPane(root, {
    projectId: project,
    editionId: edition.translation_edition_id,
    libraryId: this.appearance.libraryId,
    segmentId: null,
    notes: this.noteTools(),
    prepare: async () => {
      await this.flush();
      if (
        this.project?.project.project_id !== project ||
        this.edition?.translation_edition_id !== edition.translation_edition_id
      )
        throw new Error('Draft retained. Reopen its project and edition to send it.');
    },
    allNotes: async () => {},
    references: async () => {
      await this.openFullscreen('references', {child: true});
    },
    navigate: note =>
      this.jump(async () => {
        await this.closeFullscreen(false);
        await this.showNote(note);
      })
  });
  this.threadPane = pane;
  view.dispose = () => {
    pane.dispose();
    if (this.threadPane === pane) this.threadPane = null;
  };
  await pane.mount();
}
