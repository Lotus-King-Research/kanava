import type {Workbench} from '../main';
import {processingHistory} from '../processing_history';
import {el} from '../client';

// Processing: the open text's runs and their history. Its code loads when Processing first opens (#438).
export async function processingPlace(this: Workbench, container: HTMLElement): Promise<void> {
  if (!this.project || !this.edition) {
    container.replaceChildren(el('p', 'muted', 'Open a text to see its processing history.'));
    return;
  }
  const project = this.project,
    edition = this.edition,
    root = el('section', 'processing-workbench');
  container.replaceChildren(root);
  // Only the editions of the source's current version: after Finish advances a source, its earlier editions keep their
  // translations as history and are never sent to a run with the current ones.
  const current =
    project.source_editions.find(s => s.source_edition_id === edition.source_edition_id)
      ?.active_text_version_id ?? edition.text_version_id;
  await processingHistory(
    root,
    project.project.project_id,
    edition.source_edition_id,
    project.editions
      .filter(
        e => e.source_edition_id === edition.source_edition_id && e.text_version_id === current && !e.archived
      )
      .map(e => e.translation_edition_id),
    () => processingPlace.call(this, container),
    () => this.status?.processing?.worker_running !== false
  );
}
